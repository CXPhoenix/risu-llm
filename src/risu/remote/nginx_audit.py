import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

# MAINTAINER SETTINGS: change only after checking the linked vendor advisories.
# This is a dated offline baseline, NOT a live vulnerability scanner.
REVIEWED_ON = "2026-11-20"
SOURCE_URLS = [
    "https://nginx.org/en/security_advisories.html",
    "https://nginx.org/2026.html",
    "https://ubuntu.com/security/notices/USN-9182-1",
    "https://ubuntu.com/security/notices/USN-9159-1",
    "https://lists.debian.org/debian-security-announce/2026/msg00564.html",
]
# OS ID + VERSION_ID -> codename, full vendor fixed version, accepted lineage.
# Deliberately excludes unreviewed versions, derivatives, PPAs and custom builds.
VENDOR_BASELINES = {
    ("ubuntu", "22.04"): ("jammy", "1.18.0-6ubuntu14.24", r"1\.18\.0-6ubuntu14(?:\.[0-9]+)?"),
    ("ubuntu", "24.04"): ("noble", "1.24.0-2ubuntu7.21", r"1\.24\.0-2ubuntu7(?:\.[0-9]+)?"),
    ("ubuntu", "26.04"): ("resolute", "1.28.3-2ubuntu1.14", r"1\.28\.3-2ubuntu1(?:\.[0-9]+)?"),
    ("ubuntu", "26.10"): ("stonking", "1.30.4-7ubuntu1.3", r"1\.30\.4-7ubuntu1(?:\.[0-9]+)?"),
    ("debian", "13"): ("trixie", "1.26.3-3+deb13u11", r"1\.26\.3-3(?:\+deb13u[0-9]+)?"),
}
SUPPORTED_BINARY_PACKAGES = {"nginx", "nginx-core", "nginx-full", "nginx-light", "nginx-extras"}


def run(argv):
    try:
        return subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=20,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None


def os_release():
    result = {}
    try:
        # Parse data, never source an executable shell file.
        for line in Path("/etc/os-release").read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"ID", "VERSION_ID", "VERSION_CODENAME"}:
                result[key] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return result


def file_digest(path, algorithm="sha256"):
    digest = hashlib.new(algorithm)
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_package(binary):
    # Test the canonical path and usrmerge spelling; require an actual file match.
    candidates = {str(binary)}
    if str(binary).startswith("/usr/"):
        candidates.add(str(binary)[4:])
    for path in sorted(candidates):
        lookup = run(["dpkg-query", "-S", path])
        if not lookup or lookup.returncode:
            continue
        for line in lookup.stdout.splitlines():
            owner, sep, owned_path = line.rpartition(": ")
            if not sep or owner.split(":")[0] not in SUPPORTED_BINARY_PACKAGES:
                continue
            try:
                if Path(owned_path).resolve() != binary:
                    continue
            except OSError:
                continue
            detail = run(["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\t${source:Package}\t${Status}\n", owner])
            if not detail or detail.returncode:
                continue
            fields = detail.stdout.rstrip("\n").split("\t")
            if len(fields) == 4 and fields[3] == "install ok installed" and fields[2] == "nginx":
                return {"name": fields[0], "version": fields[1], "source": fields[2],
                        "owned_path": owned_path}
    return None


def package_file_matches(package, binary):
    control = run(["dpkg-query", "--control-show", package["name"], "md5sums"])
    if not control or control.returncode:
        return None
    for line in control.stdout.splitlines():
        match = re.fullmatch(r"([0-9a-f]{32})\s+(.+)", line)
        if not match:
            continue
        path = Path("/") / match.group(2)
        if path.resolve() == binary:
            try:
                return file_digest(binary, "md5") == match.group(1)
            except OSError:
                return None
    return None


def release_indexes(policy_text):
    indexes = {}
    current = None
    for line in policy_text.splitlines():
        match = re.match(r"^\s+[0-9]+\s+(.+?)\s*$", line)
        if match:
            current = match.group(1)
        elif current and line.strip().startswith("release "):
            fields = dict(part.split("=", 1) for part in line.strip()[8:].split(",") if "=" in part)
            indexes[current] = fields
    return indexes


def package_indexes(policy_text, installed_version):
    indexes = []
    active = False
    for line in policy_text.splitlines():
        match = re.match(r"^\s+(?:\*\*\*\s+)?(\S+)\s+[0-9]+\s*$", line)
        if match:
            active = match.group(1) == installed_version
            continue
        if active:
            match = re.match(r"^\s+[0-9]+\s+(.+?)\s*$", line)
            if match:
                indexes.append(match.group(1))
    return indexes


def package_origin_matches(package, os_id, codename):
    # apt-cache is read-only and makes no network requests. Missing apt indexes
    # produce UNKNOWN instead of trusting a package's version string alone.
    global_policy = run(["apt-cache", "policy"])
    local_policy = run(["apt-cache", "policy", package["name"]])
    if not global_policy or not local_policy or global_policy.returncode or local_policy.returncode:
        return None
    records = release_indexes(global_policy.stdout)
    indexes = package_indexes(local_policy.stdout, package["version"])
    vendor = "Ubuntu" if os_id == "ubuntu" else "Debian"
    acceptable_codenames = {codename, codename + "-security", codename + "-updates"}
    for index in indexes:
        release = records.get(index, {})
        if release.get("o") == vendor and release.get("n") in acceptable_codenames:
            return True
    return None


def nginx_source_packages():
    result = run(["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\t${source:Package}\t${Status}\n"])
    if not result or result.returncode:
        return None
    rows = []
    for line in result.stdout.splitlines():
        fields = line.split("\t")
        if len(fields) == 4 and fields[2] == "nginx" and fields[3] == "install ok installed":
            rows.append({"name": fields[0], "version": fields[1]})
    return rows


def version_meets(version, minimum):
    comparison = run(["dpkg", "--compare-versions", version, "ge", minimum])
    return comparison is not None and comparison.returncode == 0


def upstream_hint(text):
    match = re.search(r"nginx/(1\.(30|31)\.[0-9]+)", text)
    if not match:
        return "UNREVIEWED_UPSTREAM_BRANCH"
    major, minor, patch = [int(v) for v in match.group(1).split(".")]
    minimum = 7 if minor == 30 else 9
    return "VERSION_AT_REVIEWED_BASELINE_OR_NEWER_ORIGIN_UNVERIFIED" if patch >= minimum else "BELOW_UPSTREAM_BASELINE"


def running_processes(binary):
    results = []
    inspection_errors = 0
    expected = None
    if binary:
        try:
            expected = file_digest(binary)
        except OSError:
            pass
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            if entry.joinpath("comm").read_text().strip() != "nginx":
                continue
        except FileNotFoundError:
            continue
        except PermissionError:
            inspection_errors += 1
            continue
        row = {"pid": int(entry.name), "status": "UNKNOWN"}
        try:
            target = os.readlink(entry / "exe")
            # Do not read command lines, environment, loaded configuration or keys.
            if target.endswith(" (deleted)"):
                row["status"] = "RESTART_REQUIRED_OLD_EXECUTABLE"
            elif expected and file_digest(entry / "exe") == expected:
                row["status"] = "MATCHES_AUDITED_BINARY"
            else:
                row["status"] = "DIFFERENT_EXECUTABLE_REQUIRES_SEPARATE_AUDIT"
            maps = (entry / "maps").read_text()
            if any(".so" in line and line.rstrip().endswith(" (deleted)") for line in maps.splitlines()):
                row["status"] = "RESTART_REQUIRED_DELETED_SHARED_LIBRARY"
        except FileNotFoundError:
            continue
        except (PermissionError, OSError):
            inspection_errors += 1
        results.append(row)
    if inspection_errors:
        status = "UNKNOWN_PROC_ACCESS"
    elif not results:
        status = "NOT_RUNNING"
    elif all(row["status"] == "MATCHES_AUDITED_BINARY" for row in results):
        status = "ALL_MATCH_AUDITED_BINARY"
    else:
        status = "RESTART_OR_SEPARATE_AUDIT_REQUIRED"
    return {"status": status, "processes": results, "inspection_errors": inspection_errors}


def audit(require_running=False, installed_only=False):
    result = {
        "reviewed_on": REVIEWED_ON,
        "audit_time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "scope": "Nginx core and installed packages built from the vendor nginx source package; not a live CVE scan or third-party-module audit",
        "sources": SOURCE_URLS,
        "os": os_release(),
        "installed": {"status": "UNKNOWN"},
        "overall": "UNKNOWN",
        "notes": [],
    }
    name = shutil.which("nginx")
    binary = Path(name).resolve() if name else None
    result["running"] = running_processes(binary)
    if not binary:
        result["installed"] = {"status": "NOT_INSTALLED_ON_PATH"}
        result["overall"] = "NOT_INSTALLED_ON_PATH" if result["running"]["status"] == "NOT_RUNNING" else "UNKNOWN"
        return result, 4 if result["overall"] == "NOT_INSTALLED_ON_PATH" else 3
    installed = result["installed"]
    installed["binary"] = str(binary)
    version_result = run([str(binary), "-v"])
    version_text = (version_result.stdout + version_result.stderr).strip() if version_result else ""
    # Keep only the known version token, never arbitrary program output.
    match = re.search(r"nginx/[0-9]+\.[0-9]+\.[0-9]+", version_text)
    installed["reported_upstream_version"] = match.group(0) if match else "UNKNOWN"
    installed["upstream_only_hint"] = upstream_hint(version_text)
    package = find_package(binary)
    installed["package"] = package
    key = (result["os"].get("ID"), result["os"].get("VERSION_ID"))
    baseline = VENDOR_BASELINES.get(key)
    if not package or not baseline:
        result["notes"].append("Custom builds, unreviewed OS releases and vendor derivatives require manual provenance and advisory review; a version string alone is insufficient.")
        return result, 3
    codename, minimum, lineage = baseline
    installed["minimum_vendor_version"] = minimum
    installed["vendor_advisory"] = "USN-9182-1 + USN-9159-1" if key[0] == "ubuntu" else "DSA-6642-1"
    if not re.fullmatch(lineage, package["version"]):
        result["notes"].append("Installed version belongs to an unreviewed packaging lineage (for example, a PPA or distribution upgrade).")
        return result, 3
    if not version_meets(package["version"], minimum):
        installed["status"] = "UPDATE_REQUIRED"
        result["overall"] = "UPDATE_REQUIRED"
        return result, 2
    installed["matches_package_file_record"] = package_file_matches(package, binary)
    installed["vendor_apt_origin_verified"] = package_origin_matches(package, key[0], codename)
    related = nginx_source_packages()
    installed["related_source_packages"] = related
    if related is None:
        result["notes"].append("Could not verify all installed packages built from the nginx source package.")
        return result, 3
    unreviewed = [p["name"] for p in related if not re.fullmatch(lineage, p["version"])]
    outdated = [p["name"] for p in related if re.fullmatch(lineage, p["version"]) and not version_meets(p["version"], minimum)]
    if outdated:
        installed["status"] = "UPDATE_REQUIRED"
        installed["outdated_related_packages"] = outdated
        result["overall"] = "UPDATE_REQUIRED"
        return result, 2
    if unreviewed or installed["matches_package_file_record"] is not True or installed["vendor_apt_origin_verified"] is not True:
        result["notes"].append("Full vendor version is sufficient, but package identity, file integrity or cached vendor-origin evidence is incomplete. Run apt-get update from the proper vendor repositories and repeat; this audit itself changes nothing.")
        installed["unreviewed_related_packages"] = unreviewed
        return result, 3
    installed["status"] = "MEETS_REVIEWED_BASELINE"
    if installed_only:
        result["overall"] = "INSTALLED_BASELINE_MET_RUNTIME_NOT_ENFORCED"
        result["notes"].append("Installation preflight only: the deployment manager must restart its owned service and run the full --require-running audit before declaring deployment success.")
        return result, 0
    runtime = result["running"]["status"]
    if runtime == "ALL_MATCH_AUDITED_BINARY":
        result["overall"] = "MEETS_REVIEWED_BASELINE"
        return result, 0
    if runtime == "NOT_RUNNING" and not require_running:
        result["overall"] = "INSTALLED_BASELINE_MET_NOT_RUNNING"
        return result, 0
    result["overall"] = "UNKNOWN_RUNTIME" if runtime.startswith("UNKNOWN") else "RESTART_OR_START_REQUIRED"
    return result, 3


def main():
    parser = argparse.ArgumentParser(description="Read-only Nginx baseline audit; never dumps nginx configuration or API keys.")
    parser.add_argument("--json", action="store_true", help="Machine-readable report")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--require-running", action="store_true", help="Also require active Nginx processes using the audited binary")
    mode.add_argument("--installed-only", action="store_true", help="Installation preflight; runtime is reported but not enforced. Follow with a full audit after a controlled service restart.")
    options = parser.parse_args()
    report, code = audit(options.require_running, options.installed_only)
    if options.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("Nginx 安全基準檢查（唯讀）")
        print("基準日期：" + REVIEWED_ON)
        print("結論：" + report["overall"])
        print("已安裝：" + report["installed"]["status"])
        print("執行中：" + report["running"]["status"])
        if report["installed"].get("package"):
            package = report["installed"]["package"]
            print("完整套件版本：" + package["name"] + " " + package["version"])
        if report["installed"].get("minimum_vendor_version"):
            print("此發行版最低基準：" + report["installed"]["minimum_vendor_version"])
        for row in report["running"]["processes"]:
            print("程序 PID " + str(row["pid"]) + "：" + row["status"])
        for note in report["notes"]:
            print("說明：" + note)
        print("這是指定日期的已查核公告基準；不代表所有漏洞均已修復，也未檢查 雲端平台或自行管理的外層代理。")
        print("需確認最新公告：https://nginx.org/en/security_advisories.html")
        print("不輸出 nginx -T、API key 或含秘密的設定檔。")
    return code


if __name__ == "__main__":
    sys.exit(main())
