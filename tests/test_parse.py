import time
from contextlib import closing

import pytest

from risu import deploy
from risu.cli import _finish, _parser, _Stream
from risu.preflight import Check, ProtocolError, parse_report


def test_all_pass_output_gives_a_passed_report():
    stdout = (
        "RISU-PREFLIGHT 1\n"
        "check\tos\tpass\tLinux\n"
        "check\tarch\tpass\tx86_64\n"
        "check\troot\tpass\tuid=0\n"
        "check\tgpu\tpass\tFake RTX 3090, 24576 MiB\n"
    )

    report = parse_report(stdout)

    assert report.passed is True
    assert list(report.checks) == [
        Check(id="os", passed=True, detail="Linux"),
        Check(id="arch", passed=True, detail="x86_64"),
        Check(id="root", passed=True, detail="uid=0"),
        Check(id="gpu", passed=True, detail="Fake RTX 3090, 24576 MiB"),
    ]


def test_one_failed_check_fails_the_report():
    stdout = (
        "RISU-PREFLIGHT 1\n"
        "check\tos\tpass\tLinux\n"
        "check\tarch\tpass\tx86_64\n"
        "check\troot\tpass\tuid=0\n"
        "check\tgpu\tfail\tnvidia-smi not found\n"
    )

    report = parse_report(stdout)

    assert report.passed is False
    assert [check.id for check in report.checks if not check.passed] == ["gpu"]


def test_empty_output_is_a_protocol_error():
    with pytest.raises(ProtocolError):
        parse_report("")


def test_output_without_header_is_a_protocol_error():
    stdout = (
        "check\tos\tpass\tLinux\n"
        "check\tarch\tpass\tx86_64\n"
    )

    with pytest.raises(ProtocolError):
        parse_report(stdout)


def test_unknown_status_value_is_a_protocol_error():
    stdout = (
        "RISU-PREFLIGHT 1\n"
        "check\tos\tpass\tLinux\n"
        "check\tarch\t\x1b[31mskipped\x1b[0m\tx86_64\n"
    )

    with pytest.raises(ProtocolError) as raised:
        parse_report(stdout)

    assert str(raised.value) == "未知的檢查狀態：skipped"


def test_noise_before_header_and_between_checks_is_ignored():
    stdout = (
        "Welcome to GPU box!\n"
        "Last login: Mon Dec 21\n"
        "RISU-PREFLIGHT 1\n"
        "check\tos\tpass\tLinux\n"
        "bash: warning: setlocale: LC_ALL: cannot change locale\n"
        "\n"
        "check\tarch\tpass\tx86_64\n"
        "logout\n"
    )

    report = parse_report(stdout)

    assert [(check.id, check.passed) for check in report.checks] == [
        ("os", True),
        ("arch", True),
    ]


@pytest.mark.parametrize(
    "line, shown",
    [
        ("check\tos\t\x1b[31mpass\x1b[0m\n", "check os pass"),
        ("check\tos\tpass\tLinux\textra\n", "check os pass Linux extra"),
    ],
)
def test_wrong_field_count_is_a_protocol_error(line, shown):
    with pytest.raises(ProtocolError) as raised:
        parse_report("RISU-PREFLIGHT 1\n" + line)

    assert str(raised.value) == f"檢查結果的欄位數錯誤：{shown}"


def test_header_without_any_check_is_a_protocol_error():
    with pytest.raises(ProtocolError):
        parse_report("RISU-PREFLIGHT 1\n")


def test_a_fact_in_the_output_is_read_once_its_line_is_complete(capsys):
    started = 1766480000
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))
    fact = f"RISU-FACT\tbusy\tswitch\tclassic\t{started}\n"

    args = _parser().parse_args(["restart", "gpu"])

    def shown(*pieces: str) -> tuple[str, str]:
        with closing(_Stream(args)) as stream:
            for piece in pieces:
                stream("stdout", piece)
        return tuple(capsys.readouterr())

    def refused(running: str, since: str = f"開始時間 {when}") -> str:
        return f"{running}正在這台主機上執行，{since}。\n這次的 restart 沒有執行，主機上沒有任何變更。\n"

    busy = refused("risu switch（llama.cpp／vLLM）")
    assert shown(*fact) == ("", busy)
    # 標記前沒有換行的文字照常顯示；沒有結束的跳脫序列不影響之後的訊息。
    assert shown("WELCOME" + fact) == ("WELCOME\n", busy)
    assert shown("\x1b]0;title" + fact) == ("", busy)
    assert shown(f"RISU-FACT\tbusy\tswi\x1b[31mtch\tot\x07her\t{started}\n") == ("", refused("risu switch（other）"))
    assert shown("RISU-FACT\tbusy\n") == ("", refused("另一個 risu 指令", "開始時間不明"))
    # 指定的家族沒有 Deployment；另一個家族有的時候多一個值。
    unchanged = "這次的 restart 沒有執行，主機上沒有任何變更。\n"
    assert shown("RISU-FACT\tno-deployment\tclassic\n") == ("", "尚未完成首次部署。請先執行 risu deploy。\n" + unchanged)
    assert shown("RISU-FACT\tno-deployment\tbasalt\tother\n") == ("", (
        "Basalt 尚未完成首次部署。\n"
        "這台主機有另一種部署，要操作它請加 --engine llama.cpp（vLLM 亦可）。\n" + unchanged
    ))
    # 這個家族還有服務在執行時多一行停止指令；另一個家族也有時，排在它前面。
    for values, engine, another in (
        ("classic\tleftover", "llama.cpp", ""),
        ("basalt\tleftover", "basalt", ""),
        ("basalt\tother\tleftover", "basalt", "這台主機有另一種部署，要操作它請加 --engine llama.cpp（vLLM 亦可）。\n"),
    ):
        family = "Basalt" if values.startswith("basalt") else "llama.cpp／vLLM"
        assert shown(f"RISU-FACT\tno-deployment\t{values}\n") == ("", (
            f"{family} 尚未完成首次部署。\n"
            f"這種部署還有 RISU 啟動的服務在執行。停止它們：risu stop gpu --engine {engine}\n{another}{unchanged}"
        ))
    # 保存的設定讀不到：檔案位置由家族決定。
    advice = (
        "剛改過它的話，改回原來的內容即可。\n"
        "否則把這個檔案移到別處，再重新執行首次 deploy；要再給一次 --engine、模型與原本的選項。"
        "那次 deploy 會先停止這種部署還在執行的舊引擎與 Gateway。"
    )
    for family, path in (
        ("classic", "/workspace/student-llm/config.json"), ("basalt", "/workspace/basalt-llm/risu.env"),
    ):
        assert shown(f"RISU-FACT\tunreadable\t{family}\n") == (
            "", f"讀不到已保存的設定：{path}\n{advice}\n{unchanged}"
        )
    # 兩種部署都在而沒有指定；另一個家族的服務在執行時給出停止它的指令。
    needed = "這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。\n"
    assert shown("RISU-FACT\tengine-needed\n") == ("", needed + unchanged)
    for family, running, engine in (("basalt", "Basalt", "basalt"), ("classic", "llama.cpp／vLLM", "llama.cpp")):
        assert shown(f"RISU-FACT\tother-running\t{family}\n") == (
            "", f"{running} 的服務正在這台主機上執行。先停止它：risu stop gpu --engine {engine}\n{unchanged}"
        )
    # prepare 安裝系統套件時，那一行多一個值。
    installing = "risu prepare 正在這台主機上安裝系統套件，要等它做完"
    assert shown(f"RISU-FACT\tbusy\tprepare\t-\t{started}\tpackages\n") == (
        "", f"{installing}，開始時間 {when}。\n這次的 restart 沒有執行，主機上沒有任何變更。\n"
    )
    # 不認得的名稱與值的數目不對，當作一般文字清理後顯示。
    for values in (
        "port\t18081", "busy\tswitch\tclassic", "missing\tflock\textra", "unknown\tflock",
        "engine-needed\textra", "other-running", "other-running\tvllm", "other-running\tbasalt\textra",
        "no-deployment\tclassic\tleftover\tother", "no-deployment\tbasalt\tleftover\textra",
        "unreadable", "unreadable\tvllm", "unreadable\tclassic\t/etc/passwd",
    ):
        assert shown(f"\x1b[31mRISU-FACT\t{values}\x1b[0m\n") == (f"RISU-FACT\t{values}\n", "")


def test_a_port_that_another_program_holds_is_reported(capsys):
    args = _parser().parse_args(["restart", "gpu", "-p", "2222"])

    def shown(values: str) -> tuple[str, str]:
        with closing(_Stream(args)) as stream:
            stream("stdout", f"RISU-FACT\t{values}\n")
        return tuple(capsys.readouterr())

    def refused(*lines: str) -> str:
        return "\n".join([*lines, "這次的 restart 沒有執行，主機上沒有任何變更。\n"])

    held = "Port 18080 被別的程式占用：python3（PID 123）。"
    unseen = "Port 18081 被別的程式占用，這台主機沒有顯示是哪個程式。"
    stop = "這個部署的 Gateway 仍在執行，要停止它：risu stop gpu -p 2222"
    assert shown("port\t18080\t123\tpython3\t") == ("", refused(held))
    assert shown("port\t18080\t123\tpy\x1b[31mtho\x07n3\tgateway") == ("", refused(held, stop))
    assert shown("port\t18081\t\t\t") == ("", refused(unseen))
    assert shown("port\t18081\t\t\tgateway") == ("", refused(unseen, stop))
    # 值不對的行當作一般文字顯示。
    for values in (
        "port\teight\t123\tpython3\t", "port\t0\t\t\t", "port\t65536\t\t\t",
        "port\t18080\tone\tpython3\t", "port\t18080\t123\tpython3\tcaddy",
    ):
        assert shown(values) == (f"RISU-FACT\t{values}\n", ""), values


_NOT_DEPLOYED = "這次的 deploy 沒有執行，主機上沒有任何變更。\n"
_DIFFERS = "這次要求的設定和已保存的不同：\n"


def _deploy_shows(capsys, options: list[str], *lines: str) -> tuple[str, str]:
    """`risu deploy gpu <options>` 收到主機回報的這幾行事實時，寫到 stdout 與 stderr 的內容。"""
    with closing(_Stream(_parser().parse_args(["deploy", "gpu", *options]))) as stream:
        for line in lines:
            stream("stdout", f"RISU-FACT\t{line}\n")
    return tuple(capsys.readouterr())


def test_a_difference_is_listed_with_the_switch_command_once_the_deploy_is_refused(capsys):
    saved, requested = "--model-path /models/local.gguf", "--model-path /models/new.gguf"
    difference = f"difference\tmodel\t{saved}\t{requested}"
    args = _parser().parse_args(["deploy", "gpu", "--model-path", "/models/new.gguf"])

    # 只收到差異、沒有收到拒絕時，不印任何東西，也不算被拒絕。
    with closing(_Stream(args)) as stream:
        stream("stdout", f"RISU-FACT\t{difference}\n")
    assert stream.refused is False
    assert tuple(capsys.readouterr()) == ("", "")

    shown = _deploy_shows(
        capsys, ["--model-path", "/models/new.gguf"], difference, "different\tintact\tintact\trunning"
    )
    assert shown == ("", (
        f"{_DIFFERS}"
        f"  模型：已保存 {saved}；這次要求 {requested}\n"
        "執行這個變更：risu switch gpu --engine llama.cpp --model-path /models/new.gguf\n"
        f"{_NOT_DEPLOYED}"
    ))


def test_the_switch_command_keeps_the_saved_model_and_adds_only_the_changed_settings(capsys):
    commit = "0123456789abcdef0123456789abcdef01234567"
    model = ["--repo", "owner/repo", "--file", "m.gguf", "--revision", "main"]
    # --parallel 有給但和已保存的相同，不在指令裡。
    options = ["--parallel", "2", "--context", "4096", "--name", "course", *model]

    shown = _deploy_shows(
        capsys, options,
        "difference\tname\tclass-llm\tcourse",
        "difference\tcontext\t8192\t4096",
        f"different\tintact\tintact\tstopped\t--repo\towner/repo\t--file\tm.gguf\t--revision\t{commit}",
    )

    assert shown == ("", (
        f"{_DIFFERS}"
        "  名稱：已保存 class-llm；這次要求 course\n"
        "  context：已保存 8192；這次要求 4096\n"
        "執行這個變更：risu switch gpu --engine llama.cpp --repo owner/repo --file m.gguf "
        f"--revision {commit} --name course --context 4096\n"
        f"{_NOT_DEPLOYED}"
    ))
    # 已保存的模型是路徑，或整個倉庫。
    for engine, saved in (
        ("llama.cpp", "--model-path\t/models/saved.gguf"),
        ("vllm", f"--repo\towner/repo\t--revision\t{commit}"),
    ):
        _, err = _deploy_shows(
            capsys, ["--engine", engine, "--parallel", "4"],
            "difference\tparallel\t2\t4", f"different\tintact\tintact\tstopped\t{saved}",
        )
        command = f"risu switch gpu --engine {engine} {saved} --parallel 4".replace("\t", " ")
        assert err.splitlines()[-2] == f"執行這個變更：{command}", err


def test_another_engine_without_a_model_is_explained_without_any_command(capsys):
    difference = "difference\tengine\tllama.cpp\tvllm"
    listed = f"{_DIFFERS}  引擎：已保存 llama.cpp；這次要求 vllm\n"

    # 狀態不好、服務又在執行時，也只有這一行說明。
    assert _deploy_shows(capsys, ["--engine", "vllm"], difference, "different\tmissing\tmissing\trunning") == ("", (
        f"{listed}"
        "要沿用已保存的部署，加上 --engine llama.cpp 再執行一次；要換成 vllm，請用 --model-path 或 --repo 指定它的模型。\n"
        f"{_NOT_DEPLOYED}"
    ))
    # 給了新引擎的模型時照常給 switch 指令。
    assert _deploy_shows(
        capsys, ["--engine", "vllm", "--model-path", "/models/dir"], difference, "different\tintact\tintact\tstopped"
    ) == ("", (
        f"{listed}"
        "執行這個變更：risu switch gpu --engine vllm --model-path /models/dir\n"
        f"{_NOT_DEPLOYED}"
    ))


_CONTEXT_DIFFERS = "difference\tcontext\t8192\t4096"
_CONTEXT_LINES = [_DIFFERS.rstrip("\n"), "  context：已保存 8192；這次要求 4096"]
_SAVED_PATH = "--model-path\t/models/saved.gguf"
_SAVED_REPO = "--repo\towner/repo\t--file\tm.gguf\t--revision\tabc123"


def _explained(err: str) -> list[str]:
    """拒絕訊息裡，列出差異之後、最後的 switch 指令與「沒有執行」之前的說明。"""
    lines = err.splitlines()
    assert lines[:2] == _CONTEXT_LINES and lines[-1] + "\n" == _NOT_DEPLOYED, err
    return lines[2:-2]


def test_the_state_of_the_saved_files_is_explained_before_the_switch_command(capsys):
    def explained(state: str, saved: str, engine: str = "llama.cpp") -> list[str]:
        _, err = _deploy_shows(
            capsys, ["--engine", engine, "-p", "2222", "--context", "4096"],
            _CONTEXT_DIFFERS, f"different\t{state}\t{saved}",
        )
        return _explained(err)

    stop = "先停止服務：risu stop gpu -p 2222 --engine llama.cpp"
    loads = "switch 會載入這個路徑現在的檔案。"
    later_stop = "檔案恢復後仍說模型檔變了時，才停止服務：risu stop gpu -p 2222 --engine llama.cpp"
    restore = "從已保存的路徑讀不到模型檔。請先讓檔案恢復，再執行一次同樣的指令，照那時的說明做。"
    keep_running = "檔案恢復之前不要停止服務，否則啟動不回來。"
    lost = "檔案找不回來時，用 risu switch 重新指定模型（--model-path 或 --repo）。"
    unrecoverable = "停止服務之後，要等 switch 完成才有服務，原本的模型啟動不回來。"
    gone = "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個。"
    prepare = "沒有安裝的話先執行：risu prepare gpu -p 2222 --engine llama.cpp"

    def last(state: str, saved: str) -> str:
        """switch 指令那一行。"""
        _, err = _deploy_shows(
            capsys, ["-p", "2222", "--context", "4096"], _CONTEXT_DIFFERS, f"different\t{state}\t{saved}",
        )
        return err.splitlines()[-2]

    # 指令用已保存的那個路徑：等檔案恢復。
    assert explained("missing\tintact\tstopped", _SAVED_PATH) == [restore, lost]
    assert explained("missing\tintact\trunning", _SAVED_PATH) == [restore, keep_running, lost, later_stop]
    assert explained("missing\tmissing\trunning", _SAVED_PATH) == [
        restore, keep_running, lost, gone, prepare, later_stop,
    ]
    command = "risu switch gpu -p 2222 --engine llama.cpp --model-path /models/saved.gguf --context 4096"
    for running in ("stopped", "running"):
        assert last(f"missing\tintact\t{running}", _SAVED_PATH) == f"檔案恢復後，執行這個變更：{command}"
    # 指令用主機給的已保存下載模型時，switch 會重新下載它。
    again = "讀不到已保存的模型檔，switch 會重新下載它。"
    assert explained("missing\tintact\tstopped", _SAVED_REPO) == [again]
    assert explained("missing\tintact\trunning", _SAVED_REPO) == [again, unrecoverable, stop]
    assert last("missing\tintact\trunning", _SAVED_REPO).startswith("執行這個變更：risu switch ")

    changed = "已保存的模型檔，大小或修改時間和載入時不同。"
    moved = "已保存的模型路徑現在通到別的位置。"
    # 主機給的模型是倉庫時，指令不用那個路徑；是路徑時用同一個路徑。
    for model, by_repository, by_path in (
        ("changed", [changed], [changed + loads]),
        ("moved", [moved], [moved + loads]),
    ):
        assert explained(f"{model}\tintact\tstopped", _SAVED_REPO) == by_repository
        assert explained(f"{model}\tintact\trunning", _SAVED_REPO) == [*by_repository, stop]
        assert explained(f"{model}\tintact\trunning", _SAVED_PATH) == [*by_path, stop]
    assert explained("intact\tintact\trunning", _SAVED_PATH) == []

    for engine in ("llama.cpp", "vllm"):
        prepare = f"沒有安裝的話先執行：risu prepare gpu -p 2222 --engine {engine}"
        assert explained("intact\tmissing\tstopped", _SAVED_REPO, engine) == [gone, prepare]
    assert explained("intact\tmissing\trunning", _SAVED_REPO, "basalt") == [
        gone.replace("那一個。", "那一個，沒有安裝時會下載官方版。"),
        "先停止服務：risu stop gpu -p 2222 --engine basalt",
    ]

    # 模型那一項差異的兩個值相同時，也是用同一個路徑；要求別的模型時不等檔案恢復。
    path = "--model-path /models/saved.gguf"
    other = "--model-path /models/new.gguf"
    for requested, state, expected in (
        (path, "stopped", [restore, lost]),
        (other, "stopped", ["讀不到已保存的模型檔。"]),
        (other, "running", ["讀不到已保存的模型檔。", unrecoverable, "先停止服務：risu stop gpu --engine llama.cpp"]),
    ):
        _, err = _deploy_shows(
            capsys, requested.split(), f"difference\tmodel\t{path}\t{requested}", f"different\tmissing\tintact\t{state}"
        )
        assert err.splitlines()[2:-2] == expected, err


def test_the_switch_command_is_only_written_with_values_that_are_safe_to_paste(capsys):
    def last(options: list[str], *lines: str) -> tuple[str, str]:
        """拒絕訊息裡 switch 那一行，與整段訊息。"""
        _, err = _deploy_shows(capsys, options, *lines)
        said = [line for line in err.splitlines() if line.startswith(("執行這個變更", "這次要求的值"))]
        assert len(said) == 1, err
        return said[0], err

    context = ["--context", "4096"]
    described = "執行這個變更：對同一台主機、用同樣的連線選項執行 risu 的 switch，加上 --engine llama.cpp "
    # 主機給的值不是安全字元時用文字說明，控制字元清掉。
    for saved, written in (
        ("/models/my model.gguf", "/models/my model.gguf"),
        ("/models/a;rm.gguf", "/models/a;rm.gguf"),
        ("/models/a\x1b[31mb\x07.gguf", "/models/ab.gguf"),
    ):
        said, _ = last(context, _CONTEXT_DIFFERS, f"different\tintact\tintact\tstopped\t--model-path\t{saved}")
        assert said == f"{described}--model-path {written} --context 4096", saved
    # Operator 的值照既有的引號規則。
    for path, expected in (
        ("/models/my model.gguf", "執行這個變更：risu switch gpu --engine llama.cpp --model-path '/models/my model.gguf'"),
        ("/models/it's.gguf", f"{described}--model-path /models/it's.gguf"),
    ):
        said, _ = last(
            ["--model-path", path], f"difference\tmodel\t--model-path /a.gguf\t--model-path {path}",
            "different\tintact\tintact\tstopped",
        )
        assert said == expected
    # 這次要求的值被遮蔽時不給指令。
    key = "sk-risu-" + "0123456789abcdef" * 4
    said, err = last(
        ["--model-path", f"/models/{key}.gguf"],
        "difference\tmodel\t--model-path /a.gguf\t--model-path /models/[REDACTED].gguf",
        "different\tintact\tintact\tstopped",
    )
    assert said == (
        "這次要求的值含有 API Key，所以不顯示指令。"
        "要執行這個變更，請對同一台主機、用同樣的連線選項執行 risu switch，加上這次 deploy 的選項。"
    )
    assert key not in err


def test_a_deploy_with_the_same_settings_is_told_how_to_reload_the_model(capsys):
    assert _deploy_shows(
        capsys, ["--context", "8192"], f"different\tchanged\tintact\tstopped\t{_SAVED_REPO}"
    ) == ("", (
        "這次要求的設定和已保存的相同，但要啟動推論引擎，而它需要的檔案和載入時不同，或不在。\n"
        "已保存的模型檔，大小或修改時間和載入時不同。\n"
        "重新載入模型：risu switch gpu --engine llama.cpp --repo owner/repo --file m.gguf --revision abc123\n"
        f"{_NOT_DEPLOYED}"
    ))


def test_a_first_deploy_without_a_model_is_told_how_to_name_one(capsys):
    said = "這台主機還沒有部署，首次 deploy 要指定模型：--model-path，或 --repo（llama.cpp 與 basalt 另加 --file）。\n"

    for family in ("classic", "basalt"):
        assert _deploy_shows(capsys, [], f"no-model\t{family}") == ("", said + _NOT_DEPLOYED)
    for family, name, option in (
        ("classic", "llama.cpp／vLLM", "--engine basalt。"), ("basalt", "Basalt", "--engine llama.cpp（vLLM 亦可）。"),
    ):
        first = said.replace("這台主機還沒有部署", f"{name} 尚未完成首次部署")
        assert _deploy_shows(capsys, [], f"no-model\t{family}\tother") == (
            "", f"{first}這台主機有另一種部署，要操作它請加 {option}\n{_NOT_DEPLOYED}"
        )


def test_a_line_that_is_not_a_whole_known_fact_is_shown_as_ordinary_text(capsys):
    for values in (
        "no-model", "no-model\tvllm", "no-model\tclassic\tleftover", "no-model\tclassic\tother\textra",
        "difference", "difference\tport\t1\t2", "difference\tname\ta", "difference\tname\ta\tb\tpackages",
        "different", "different\tintact\tintact", "different\tgone\tintact\trunning",
        "different\tintact\tchanged\trunning", "different\tintact\tintact\tunknown",
        "different\tintact\tintact\trunning\t--model-path",
        "different\tintact\tintact\trunning\t--model-path\t",
        "different\tintact\tintact\trunning\t--model-path\t/m\textra",
        "different\tintact\tintact\trunning\t--repo\ta/b",
        "different\tintact\tintact\trunning\t--repo\ta/b\t--file\tm.gguf",
        "different\tintact\tintact\trunning\t--repo\ta/b\t--revision\t",
        "different\tintact\tintact\trunning\t--name\tx",
        "saved\tllama.cpp\tn\t/m\t1", "saved\tother\tn\t/m\t1\t1", "saved\tvllm\tn\t/m\tmany\t1",
        "saved\tvllm\tn\t/m\t1\t1\textra",
        "files\tintact", "files\tgone\tintact", "files\tintact\tintact\t--model-path", "files\tintact\tintact\trunning",
        "service\tproxy\tstopped\t18080\t", "service\tengine\tdead\t18080\t", "service\tengine\tstopped\t0\t",
        "service\tengine\tlistening\t18080\tone", "service\tengine\tlistening\t18080",
        "loaded\tn\t/m\t1", "loaded\tn\t/m\t1\t1\textra",
        "leftover", "leftover\tvllm", "leftover\tclassic\textra",
        "check\tsaved\tprocess", "check\tnow\tprocess\tpass", "check\tsaved\tdisk\tpass",
        "check\tsaved\tprocess\tpass\textra", "check\tsaved\tprocess\tfail",
        "check\tsaved\tprocess\topen\tstopped\tengine",
        "check\tsaved\tprocess\tfail\tstopped\tproxy", "check\tsaved\tprocess\tfail\tsilent\tengine",
        "check\tsaved\tprocess\tfail\tforeign\teighty\t1\tp", "check\tsaved\tmodel\tfail\tname\ta",
        "check\tsaved\tmodel\tunknown\thttp\tabc", "check\tsaved\tmodel\tunknown\tinternal-key\tlost",
        "check\tsaved\tkey\topen\tmodels\tsome\t200", "check\tsaved\tkey\tfail\toutside\t/x",
        "check\tsaved\treply\tfail\tempty\textra",
    ):
        assert _deploy_shows(capsys, [], values) == (f"RISU-FACT\t{values}\n", ""), values

    # 認得的結果先收著，不印任何東西，也不算被拒絕。
    stream = _Stream(_parser().parse_args(["status", "gpu"]))
    with closing(stream):
        for values in (
            "saved\tllama.cpp\tclass-llm\t/m/a.gguf\t8192\t", "files\tchanged\tintact\t--model-path\t/m/a.gguf",
            "service\tengine\tsilent\t18080\t101 102", "service\tgateway\tstopped\t18081\t",
            "loaded\t\t/m/a.gguf\t\t", "leftover\tbasalt\tother", "check\tsaved\tprocess\tpass",
            "check\tearlier\tprocess\tfail\tforeign\t18080\t\t",
        ):
            stream("stdout", f"RISU-FACT\t{values}\n")
    assert stream.refused is False
    assert stream.results == [
        deploy.Saved("llama.cpp", "class-llm", "/m/a.gguf", "8192", ""),
        deploy.Files("changed", "intact", ("--model-path", "/m/a.gguf")),
        deploy.Service("engine", "silent", 18080, ("101", "102")),
        deploy.Service("gateway", "stopped", 18081, ()),
        deploy.Loaded("", "/m/a.gguf", "", ""),
        deploy.Leftover("basalt", True),
        deploy.Check("saved", "process", "pass"),
        deploy.Check("earlier", "process", "fail", "foreign", ("18080", "", "")),
    ]
    assert tuple(capsys.readouterr()) == ("", "")
    # 保存的設定先回報時，拒絕訊息只列差異。
    saved = "saved\tllama.cpp\tclass-llm\t/m/a.gguf\t8192\t2"
    difference, different = "difference\tname\ta\tb", "different\tintact\tintact\tstopped"
    assert _deploy_shows(capsys, ["--name", "b"], saved, difference, different) == _deploy_shows(
        capsys, ["--name", "b"], difference, different
    )

    # 沒有收到換行的最後一行不解讀成事實。
    for values in (
        "different\tintact\tintact\trunning\t--model-path\t/models/a", "no-model\tclassic",
        "difference\tname\ta\tb",
    ):
        stream = _Stream(_parser().parse_args(["deploy", "gpu"]))
        with closing(stream):
            stream("stdout", f"RISU-FACT\t{values}")
        assert (stream.refused, stream.results) == (False, []), values
        assert tuple(capsys.readouterr()) == (f"RISU-FACT\t{values}", ""), values


def _check(item: str, result: str, reason: str = "", *values: str) -> deploy.Check:
    return deploy.Check("saved", item, result, reason, values)


_SAVED = deploy.Saved("llama.cpp", "class-llm", "/models/a.gguf", "8192", "2")


def test_the_conclusion_of_status_is_the_first_that_applies():
    stopped = [deploy.Service("engine", "stopped", 18080, ()), deploy.Service("gateway", "stopped", 18081, ())]
    passed = {item: _check(item, "pass") for item in ("process", "model", "key")}
    # 依結論的順序：讓它成立的一項檢查。
    order = [
        ("partly", _check("process", "fail", "stopped", "engine")),
        ("no-answer", _check("key", "no-answer", "timeout")),
        ("different", _check("model", "fail", "name", "class-llm", "other")),
        ("unknown", _check("model", "unknown", "http", "500")),
        ("key-failed", _check("key", "fail", "valid", "401")),
    ]
    every = [check for _, check in order]

    assert deploy.conclude([deploy.Leftover("classic", False), _SAVED, *stopped, *every]) == "leftover"
    assert deploy.conclude([*stopped, *every]) is None
    assert deploy.conclude([_SAVED, *stopped, *every[1:]]) == "no-processes"
    assert deploy.conclude([_SAVED, *stopped, *every]) == "stopped"
    # 只有一個服務沒有在執行，不是已停止。
    assert deploy.conclude([_SAVED, stopped[0], *every]) == "partly"
    for position, (expected, _) in enumerate(order):
        later = every[position:] if position == 0 else [passed["process"], *every[position:]]
        # 模型檢查沒有回報比 Key 檢查沒有通過先成立，所以只剩 Key 那一項時補上通過的模型檢查。
        if not any(check.item == "model" for check in later):
            later = [*later, passed["model"]]
        assert deploy.conclude([_SAVED, *later]) == expected, expected
    for expected, model, key in (
        ("no-answer", _check("model", "no-answer", "busy", "503"), passed["key"]),
        ("unknown", _check("model", "unknown", "format"), _check("key", "fail", "valid", "500")),
        ("unknown", _check("model", "unknown", "not-asked"), _check("key", "open", "chat", "none", "200")),
        ("key-failed", _check("model", "unknown", "key-refused", "401"), _check("key", "fail", "valid", "401")),
        ("key-failed", _check("model", "unknown", "key-refused", "401"), passed["key"]),
        ("key-failed", _check("model", "unknown", "key-file"), _check("key", "fail", "key-file", "/key")),
        ("key-failed", passed["model"], _check("key", "open", "models", "none", "200")),
        ("unknown", _check("model", "unknown", "internal-key", "refused"), passed["key"]),
        ("unknown", passed["model"], _check("key", "unknown", "not-asked")),
        ("unknown", passed["model"], None),
        ("unknown", None, passed["key"]),
        ("running", passed["model"], passed["key"]),
    ):
        checks = [check for check in (passed["process"], model, key) if check]
        assert deploy.conclude([_SAVED, *checks]) == expected, checks


def _script_ends(capsys, command: str, status: int, *lines: str) -> tuple[int, str, str]:
    """`risu <command>` 收到這幾行事實、腳本以 status 結束時的 exit status、stdout 與 stderr。"""
    args = _parser().parse_args(command.split())
    with closing(_Stream(args)) as stream:
        for line in lines:
            stream("stdout", f"RISU-FACT\t{line}\n")
    code = _finish(args, stream, status)
    return (code, *capsys.readouterr())


def _text(*lines: str) -> str:
    return "".join(f"{line}\n" for line in lines)


_HOST_SAVED = "saved\tllama.cpp\tclass-llm\t/m/a.gguf\t8192\t2"
_SAVED_LINE = "已保存的設定：引擎 llama.cpp，名稱 class-llm，模型 /m/a.gguf，context 8192，parallel 2"
_LOADED = "loaded\tclass-llm\t/m/a.gguf\t8192\t2"
_LOADED_LINE = "載入的設定：名稱 class-llm，模型 /m/a.gguf，context 8192，parallel 2"
_INTACT = "files\tintact\tintact\t--model-path\t/m/a.gguf"
_CHANGED = "files\tchanged\tintact\t--model-path\t/m/a.gguf"
_ENGINE_UP = "service\tengine\tlistening\t18080\t101 102"
_GATEWAY_UP = "service\tgateway\tlistening\t18081\t103"
_ENGINE_LINE = "推論引擎：PID 101、102，port 18080"
_GATEWAY_LINE = "Gateway：PID 103，port 18081"
_PROCESS_OK = "check\tsaved\tprocess\tpass"
_MODEL_OK = "check\tsaved\tmodel\tpass"
_KEY_OK = "check\tsaved\tkey\tpass"
_MODEL_NOT_ASKED = "check\tsaved\tmodel\tunknown\tnot-asked"
_KEY_NOT_ASKED = "check\tsaved\tkey\tunknown\tnot-asked"
_NOT_ASKED_LINE = "推論引擎沒有在監聽，所以沒有問它載入的模型。"
# 下一步裡 AC-59 的那幾行：保存的模型檔變了，服務還在執行。
_RELOAD_LINES = [
    "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
    "先停止服務：risu stop gpu --engine llama.cpp",
    "重新載入模型：risu switch gpu --engine llama.cpp --model-path /m/a.gguf",
]


def test_status_concludes_from_the_checks_and_says_the_next_step(capsys):
    def status(*lines: str) -> tuple[int, str, str]:
        return _script_ends(capsys, "status gpu", 0, *lines)

    running = "正在執行：程序、模型與 Key 的檢查都通過。"
    healthy = [_ENGINE_UP, _GATEWAY_UP, _PROCESS_OK, _MODEL_OK, _KEY_OK]
    assert status(_HOST_SAVED, _INTACT, _LOADED, *healthy) == (0, _text(
        running, _SAVED_LINE, _LOADED_LINE, _ENGINE_LINE, _GATEWAY_LINE
    ), "")
    # 空的值連名稱一起省略；讀不到執行中的 context 或 parallel 時說出來，Basalt 沒有 parallel。
    unread = "讀不到執行中的 {}，沒有列入檢查。"
    for engine, missing in (("llama.cpp", ["context", "parallel"]), ("basalt", ["context"])):
        assert status(f"saved\t{engine}\tn\t/m\t\t", "loaded\t\t/m\t\t", *healthy[2:]) == (0, _text(
            running, *map(unread.format, missing), f"已保存的設定：引擎 {engine}，名稱 n，模型 /m", "載入的設定：模型 /m"
        ), "")
    assert status("saved\tllama.cpp\tn\t/m\t\t", "loaded\t\t\t\t", *healthy[2:]) == (
        0, _text(running, "已保存的設定：引擎 llama.cpp，名稱 n，模型 /m"), ""
    )

    # 已停止：原因不重複列出沒有執行的服務，Gateway 沒有在監聽時不說沒有檢查它；沒有下一步。
    assert status(
        _HOST_SAVED, _CHANGED, "service\tengine\tstopped\t18080\t", "service\tgateway\tstopped\t18081\t",
        "check\tsaved\tprocess\tfail\tstopped\tengine", "check\tsaved\tprocess\tfail\tstopped\tgateway",
        _MODEL_NOT_ASKED, _KEY_NOT_ASKED,
    ) == (0, _text("已停止：推論引擎與 Gateway 都沒有在執行。", _NOT_ASKED_LINE, _SAVED_LINE), "")

    partly = "部分執行：推論引擎與 Gateway 沒有都正常執行。"
    assert status(
        _HOST_SAVED, _INTACT, "service\tengine\tstopped\t18080\t", _GATEWAY_UP,
        "check\tsaved\tprocess\tfail\tforeign\t18080\t555\tpy\x1b[31mthon3", _MODEL_NOT_ASKED, _KEY_NOT_ASKED,
    ) == (0, _text(
        partly,
        "Port 18080 被別的程式占用：python3（PID 555）。",
        _NOT_ASKED_LINE,
        "推論引擎的 port 被別的程式占用，所以沒有檢查 Gateway 有沒有檢查 API Key。",
        _SAVED_LINE, _GATEWAY_LINE,
        "先處理占用 port 的那個程式，再做下面的步驟。",
        "重新啟動：risu restart gpu --engine llama.cpp",
    ), "")
    # 保存的模型檔變了時，下一步改成重新載入的步驟。
    assert status(
        _HOST_SAVED, _CHANGED, "service\tengine\tsilent\t18080\t101", _GATEWAY_UP,
        "check\tsaved\tprocess\tfail\tsilent\tengine\t18080", _MODEL_NOT_ASKED, _KEY_OK,
    ) == (0, _text(
        partly, "推論引擎有程序，但沒有在監聽 port 18080。", _NOT_ASKED_LINE, _SAVED_LINE,
        "推論引擎：PID 101，port 18080", _GATEWAY_LINE, *_RELOAD_LINES,
    ), "")

    # 下一步的引擎是主機保存的那一個。
    assert status(
        "saved\tvllm\tclass-llm\t/m/dir\t8192\t2", "files\tintact\tintact\t--model-path\t/m/dir",
        "loaded\to\x1b[31mther\t/m/other\t4096\t1", _ENGINE_UP, _GATEWAY_UP, _PROCESS_OK,
        "check\tsaved\tmodel\tfail\tname\tclass-llm\to\x1b[31mther",
        "check\tsaved\tmodel\tfail\tpath\t/m/dir\t/m/other",
        "check\tsaved\tmodel\tfail\tcontext\t8192\t4096", "check\tsaved\tmodel\tfail\tparallel\t2\t1", _KEY_OK,
    ) == (0, _text(
        "和保存的設定不同：執行中的模型或設定不是已保存的。",
        "名稱：已保存 class-llm；執行中 other",
        "模型：已保存 /m/dir；執行中 /m/other",
        "context：已保存 8192；執行中 4096",
        "parallel：已保存 2；執行中 1",
        "已保存的設定：引擎 vllm，名稱 class-llm，模型 /m/dir，context 8192，parallel 2",
        "載入的設定：名稱 other，模型 /m/other，context 4096，parallel 1",
        _ENGINE_LINE, _GATEWAY_LINE,
        "載入已保存的設定：risu restart gpu --engine vllm",
    ), "")

    # 沒有回報檔案狀態時給 restart；保存的模型是下載的時，指令不沿用路徑，也不說會載入那個路徑的檔案。
    repo = ["--repo", "owner/repo", "--file", "m.gguf", "--revision", "abc123"]
    stopped_gateway = "check\tsaved\tprocess\tfail\tstopped\tgateway"
    for files, steps in (
        ([], ["重新啟動：risu restart gpu --engine llama.cpp"]),
        (["\t".join(["files", "changed", "intact", *repo])], [
            "已保存的模型檔，大小或修改時間和載入時不同。",
            "先停止服務：risu stop gpu --engine llama.cpp",
            f"重新載入模型：risu switch gpu --engine llama.cpp {' '.join(repo)}",
        ]),
    ):
        assert status(_HOST_SAVED, *files, _ENGINE_UP, stopped_gateway, _MODEL_OK, _KEY_OK) == (
            0, _text(partly, "Gateway 沒有在執行。", _SAVED_LINE, _ENGINE_LINE, *steps), ""
        ), files


def test_status_uses_the_latest_report_of_a_service(capsys):
    # 檢查途中服務不見了：腳本再回報一次，結論、服務行與下一步都用最後一次。
    assert _script_ends(
        capsys, "status gpu", 0, _HOST_SAVED, _CHANGED, _ENGINE_UP, _GATEWAY_UP, _PROCESS_OK,
        "service\tengine\tstopped\t18080\t", "check\tsaved\tprocess\tfail\tstopped\tengine", _MODEL_NOT_ASKED,
    ) == (0, _text(
        "部分執行：推論引擎與 Gateway 沒有都正常執行。", "推論引擎沒有在執行。", _NOT_ASKED_LINE, _SAVED_LINE, _GATEWAY_LINE,
        *_RELOAD_LINES,
    ), "")


def test_status_says_when_to_look_again_and_when_the_model_cannot_be_told(capsys):
    def status(files: str, *checks: str) -> tuple[int, str, str]:
        return _script_ends(capsys, "status gpu", 0, _HOST_SAVED, files, _ENGINE_UP, _GATEWAY_UP, _PROCESS_OK, *checks)

    def said(conclusion: str, reasons: list[str], *steps: str) -> str:
        return _text(conclusion, *reasons, _SAVED_LINE, _ENGINE_LINE, _GATEWAY_LINE, *steps)

    silent = "沒有回應：服務可能正忙，或還在載入模型。"
    untold = "無法判斷狀態，原因如下："
    again = "稍後再看一次：risu status gpu --engine llama.cpp"
    restart = "一直這樣時重新啟動：risu restart gpu --engine llama.cpp"
    later = ["一直這樣時，才照下面的步驟做：", *_RELOAD_LINES]
    for check, reason in (
        ("model\tno-answer\ttimeout", "推論引擎沒有回答模型的查詢。"),
        ("model\tno-answer\tbusy\t503", "推論引擎以 HTTP 503 回應模型清單的查詢。"),
        ("key\tno-answer\tunconfirmed", "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。"),
        ("key\tno-answer\ttimeout", "檢查 API Key 的請求沒有得到回應。"),
        ("key\tno-answer\tbusy\t502", "Gateway 以 HTTP 502 回應模型清單的查詢。"),
    ):
        other = _KEY_OK if check.startswith("model") else _MODEL_OK
        lines = (f"check\tsaved\t{check}", other)
        assert status(_INTACT, *lines) == (0, said(silent, [reason], again, restart), ""), check
        assert status(_CHANGED, *lines) == (0, said(silent, [reason], again, *later), ""), check

    for check, reason in (
        ("http\t500", "推論引擎以 HTTP 500 回應，無法得知載入的模型。"),
        ("format", "看不懂推論引擎的回答，無法得知載入的模型。"),
    ):
        lines = (f"check\tsaved\tmodel\tunknown\t{check}", _KEY_OK)
        assert status(_INTACT, *lines) == (1, said(untold, [reason], again, restart), ""), check
        assert status(_CHANGED, *lines) == (1, said(untold, [reason], again, *later), ""), check

    # 部分執行，又有沒有回應的檢查：檔案不完好時一樣先再看一次，不急著停止服務；完好時照舊。
    partly = "部分執行：推論引擎與 Gateway 沒有都正常執行。"
    lines = (
        "service\tgateway\tstopped\t18081\t", "check\tsaved\tprocess\tfail\tstopped\tgateway",
        "check\tsaved\tmodel\tno-answer\ttimeout", _KEY_NOT_ASKED,
    )
    reasons = ["Gateway 沒有在執行。", "推論引擎沒有回答模型的查詢。"]
    for files, steps in ((_CHANGED, [again, *later]), (_INTACT, ["重新啟動：risu restart gpu --engine llama.cpp"])):
        assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, files, _ENGINE_UP, *lines) == (
            0, _text(partly, *reasons, _SAVED_LINE, _ENGINE_LINE, *steps), ""
        ), files

    # vLLM 的內部金鑰：檔案不在或被拒絕時重新啟動；格式不能用時不給，restart 會拒絕它。
    for value, reason, restarts in (
        ("missing", "vLLM 的內部金鑰檔不在，無法得知載入的模型。", True),
        ("refused", "vLLM 不接受內部金鑰檔現在的金鑰，無法得知載入的模型。", True),
        ("unusable", "vLLM 的內部金鑰檔不能用，無法得知載入的模型。", False),
    ):
        lines = (f"check\tsaved\tmodel\tunknown\tinternal-key\t{value}", _KEY_OK)
        steps = ["重新啟動：risu restart gpu --engine llama.cpp"] if restarts else []
        assert status(_INTACT, *lines) == (1, said(untold, [reason], *steps), ""), value
        assert status(_CHANGED, *lines) == (1, said(untold, [reason], *(_RELOAD_LINES if restarts else [])), ""), value


def test_status_reports_a_failed_key_check_and_always_an_open_gateway(capsys):
    def status(*lines: str) -> tuple[int, str, str]:
        return _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _CHANGED, _ENGINE_UP, _GATEWAY_UP, *lines)

    def said(conclusion: str, reasons: list[str], *steps: str) -> str:
        return _text(conclusion, *reasons, _SAVED_LINE, _ENGINE_LINE, _GATEWAY_LINE, *steps)

    failed = "Key 檢查沒有通過："
    untold = "無法判斷狀態，原因如下："
    stop = "先停止服務：risu stop gpu --engine llama.cpp"
    for check, reason in (
        ("engine\t200", "推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 200）。"),
        ("engine\t503", "推論引擎以 HTTP 503 回應，無法確認它會不會拒絕錯誤的 Key。"),
        ("valid\t401", "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。"),
        ("outside\t/metrics\t200", "/metrics 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。"),
    ):
        lines = (_PROCESS_OK, _MODEL_OK, f"check\tsaved\tkey\tfail\t{check}")
        assert status(*lines) == (0, said(failed, [reason], *_RELOAD_LINES), ""), check

    refused = "推論引擎不接受 API Key 檔現在的 Key（HTTP 401），無法得知載入的模型。"
    assert status(
        _PROCESS_OK, "check\tsaved\tmodel\tunknown\tkey-refused\t401", "check\tsaved\tkey\tfail\tvalid\t401"
    ) == (0, said(failed, [refused, "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。"], *_RELOAD_LINES), "")
    unusable = [
        "API Key 檔不能用，所以沒有問推論引擎載入的模型。", "API Key 檔不存在、讀不到或內容不能用：/w/api-key.txt",
    ]
    key_file = [
        _PROCESS_OK, "check\tsaved\tmodel\tunknown\tkey-file", "check\tsaved\tkey\tfail\tkey-file\t/w/api-key.txt",
    ]
    # Key 檔不能用，保存的檔案又不完好：switch 會因為 Key 檔被拒絕，所以先恢復它，不停止還在提供服務的引擎。
    restore = [
        "先恢復 API Key 檔：/w/api-key.txt", "恢復之前不要停止服務。",
        "恢復之後再看一次：risu status gpu --engine llama.cpp",
    ]
    assert status(*key_file) == (0, said(failed, unusable, *restore), "")
    assert status(_PROCESS_OK, _MODEL_OK, key_file[2]) == (0, said(failed, unusable[1:], *restore), "")
    unconfirmed = "check\tsaved\tkey\tno-answer\tunconfirmed"
    unconfirmed_line = "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。"
    assert status(*key_file, unconfirmed) == (
        0, said("沒有回應：服務可能正忙，或還在載入模型。", [*unusable, unconfirmed_line], *restore), ""
    )
    # 沒有服務在執行時不說不要停止；檔案完好時照舊給 restart，它拒絕時不停止服務。
    assert _script_ends(
        capsys, "status gpu", 0, _HOST_SAVED, _CHANGED, "check\tsaved\tprocess\tfail\tstopped\tengine", *key_file[1:]
    ) == (0, _text(
        "部分執行：推論引擎與 Gateway 沒有都正常執行。", "推論引擎沒有在執行。", *unusable, _SAVED_LINE, restore[0], restore[2]
    ), "")
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *key_file) == (
        0, _text(failed, *unusable, _SAVED_LINE, "重新啟動：risu restart gpu --engine llama.cpp"), ""
    )

    # Key 檔不存在或是空的（Basalt）：restart 會建立新的 Key，給這個指令時一併說明。
    missing = "check\tsaved\tkey\tfail\tkey-missing\t/w/api-key.txt"
    missing_line = "API Key 檔不存在或是空的：/w/api-key.txt"
    two = [
        "找得回原本的 API Key 檔時，先恢復它，再看一次：risu status gpu --engine llama.cpp",
        "找不回來時才重新啟動，會建立新的 Key，先前發出的 Key 全部失效：risu restart gpu --engine llama.cpp",
    ]
    key_missing = [*key_file[:2], missing]
    reasons = [unusable[0], missing_line]
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *key_missing) == (
        0, _text(failed, *reasons, _SAVED_LINE, *two), ""
    )
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *key_missing, unconfirmed) == (
        0, _text(
            "沒有回應：服務可能正忙，或還在載入模型。", *reasons, unconfirmed_line, _SAVED_LINE,
            "稍後再看一次：risu status gpu --engine llama.cpp", *two,
        ), ""
    )
    # 保存的檔案不完好時和其他不能用的 Key 檔一樣，另外給找不回來時的指令；沒有檢查 Key 的 Gateway 只給停止指令。
    basalt = "saved\tbasalt\tclass-llm\t/m/a.basalt\t8192\t"
    basalt_line = "已保存的設定：引擎 basalt，名稱 class-llm，模型 /m/a.basalt，context 8192"
    changed = "files\tchanged\tintact\t--model-path\t/m/a.basalt"
    again = "恢復之後再看一次：risu status gpu --engine basalt"
    choose = "找不回來時，重新指定模型（加上 --model-path，或 --repo 與 --file）。"
    assert _script_ends(capsys, "status gpu", 0, basalt, changed, _ENGINE_UP, _GATEWAY_UP, *key_missing) == (0, _text(
        failed, *reasons, basalt_line, _ENGINE_LINE, _GATEWAY_LINE, *restore[:2], again,
        f"{choose}這會停止現在的服務並建立新的 Key，先前發出的 Key 全部失效：risu switch gpu --engine basalt",
    ), "")
    assert _script_ends(
        capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *key_missing, "check\tsaved\tkey\topen\tmodels\tnone\t200"
    ) == (0, _text(
        failed, *reasons, "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。",
        _SAVED_LINE, "先停止服務：risu stop gpu --engine llama.cpp",
    ), "")

    # 已停止時只有 Key 檔不存在或是空的有下一步；其他不能用的 Key 檔沒有。
    down = [
        "service\tengine\tstopped\t18080\t", "service\tgateway\tstopped\t18081\t",
        "check\tsaved\tprocess\tfail\tstopped\tengine", "check\tsaved\tprocess\tfail\tstopped\tgateway",
        _MODEL_NOT_ASKED,
    ]
    stopped = "已停止：推論引擎與 Gateway 都沒有在執行。"
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *down, missing, _KEY_NOT_ASKED) == (
        0, _text(stopped, _NOT_ASKED_LINE, missing_line, _SAVED_LINE, *two), ""
    )
    # 別的程式占用 port 時 restart 會被拒絕：先說要處理它。
    foreign = "check\tsaved\tprocess\tfail\tforeign\t18081\t7\tcaddy"
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *down, foreign, missing, _KEY_NOT_ASKED) == (0, _text(
        stopped, _NOT_ASKED_LINE, "Port 18081 被別的程式占用：caddy（PID 7）。", missing_line, _SAVED_LINE,
        "先處理占用 port 的那個程式，再做下面的步驟。", *two,
    ), "")
    assert _script_ends(capsys, "status gpu", 0, basalt, changed, *down, missing, _KEY_NOT_ASKED) == (0, _text(
        stopped, _NOT_ASKED_LINE, missing_line, basalt_line, restore[0], again,
        f"{choose}這會建立新的 Key，先前發出的 Key 全部失效：risu switch gpu --engine basalt",
    ), "")
    assert _script_ends(capsys, "status gpu", 0, _HOST_SAVED, _INTACT, *down, key_file[2], _KEY_NOT_ASKED) == (
        0, _text(stopped, _NOT_ASKED_LINE, unusable[1], _SAVED_LINE), ""
    )

    # Gateway 沒有檢查 API Key 時，不論結論是什麼，都說出來並只給停止指令。
    opened = "check\tsaved\tkey\topen\tmodels\tnone\t200"
    open_line = "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。"
    assert status(*key_file, opened) == (0, said(failed, [*unusable, open_line], stop), "")
    assert status(_PROCESS_OK, _MODEL_OK, "check\tsaved\tkey\topen\tchat\twrong\t200") == (
        0, said(failed, ["Gateway 沒有檢查 API Key：帶錯誤 Key 的對話請求得到 HTTP 200，不是 401。"], stop), ""
    )
    for code, conclusion, checks, reasons in (
        (0, "部分執行：推論引擎與 Gateway 沒有都正常執行。",
         [_MODEL_NOT_ASKED, "check\tsaved\tprocess\tfail\tstopped\tengine"],
         [_NOT_ASKED_LINE, "推論引擎沒有在執行。"]),
        (0, "沒有回應：服務可能正忙，或還在載入模型。",
         [_PROCESS_OK, "check\tsaved\tmodel\tno-answer\ttimeout"], ["推論引擎沒有回答模型的查詢。"]),
        (0, "和保存的設定不同：執行中的模型或設定不是已保存的。",
         [_PROCESS_OK, "check\tsaved\tmodel\tfail\tname\tclass-llm\tb"], ["名稱：已保存 class-llm；執行中 b"]),
        (1, untold, [_PROCESS_OK, "check\tsaved\tmodel\tunknown\tformat"],
         ["看不懂推論引擎的回答，無法得知載入的模型。"]),
    ):
        assert status(*checks, opened) == (code, said(conclusion, [*reasons, open_line], stop), ""), conclusion


def test_status_reports_leftover_services_an_operation_in_progress_and_a_script_that_fails(capsys):
    def status(code: int, *lines: str) -> tuple[int, str, str]:
        return _script_ends(capsys, "status gpu", code, *lines)

    started = 1766480000
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))
    opened = "check\tsaved\tkey\topen\tmodels\tnone\t200"
    open_line = "Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。"
    stop = "先停止服務：risu stop gpu --engine llama.cpp"

    # 殘留服務：指令的引擎由家族決定；另一個家族有部署時，最後說怎麼操作它。
    for values, family, another, engine in (
        ("classic", "llama.cpp／vLLM", [], "llama.cpp"),
        ("basalt\tother", "Basalt", ["這台主機有另一種部署，要操作它請加 --engine llama.cpp（vLLM 亦可）。"], "basalt"),
    ):
        said = f"殘留服務：{family} 沒有保存的設定，但 RISU 啟動的服務還在執行。"
        assert status(0, _ENGINE_UP, f"leftover\t{values}") == (
            0, _text(said, _ENGINE_LINE, f"停止它們：risu stop gpu --engine {engine}", *another), ""
        )

    # 操作進行中就是結論：收到時印出那一行，腳本的 exit status 不影響，只有沒有檢查 Key 時給下一步。
    busy = f"busy\tswitch\tclassic\t{started}"
    running = f"操作進行中：switch（llama.cpp／vLLM），開始時間 {when}"
    results = [_HOST_SAVED, _CHANGED, _ENGINE_UP, "check\tsaved\tprocess\tfail\tstopped\tgateway"]
    shown = [running, "Gateway 沒有在執行。", _SAVED_LINE, _ENGINE_LINE]
    for code in (0, 1):
        assert status(code, busy, *results) == (0, _text(*shown), "")
    assert status(1, busy, *results, opened) == (
        0, _text(running, "Gateway 沒有在執行。", open_line, _SAVED_LINE, _ENGINE_LINE, f"等那個操作結束，{stop}"), ""
    )
    assert status(0, busy) == (0, _text(running), "")
    # 操作進行中時，殘留服務不另外下結論，也不給停止指令。
    assert status(0, busy, "leftover\tclassic") == (0, _text(running), "")
    assert status(0, "busy") == (0, _text("操作進行中：另一個 risu 指令，開始時間不明"), "")
    # 操作進行中而指令被拒絕：兩行都說，exit 1。
    needed = "這台主機同時有兩種部署，請加上 --engine 指定要操作哪一個。"
    assert status(1, busy, "engine-needed") == (1, _text(running), _text(needed))
    assert status(1, "engine-needed") == (1, "", _text(needed))
    assert status(1, "no-deployment\tclassic") == (1, "", "尚未完成首次部署。請先執行 risu deploy。\n")
    # prepare 不是操作：照常下結論。
    healthy = [_ENGINE_UP, _GATEWAY_UP, _PROCESS_OK, _MODEL_OK, _KEY_OK]
    assert status(0, f"busy\tprepare\t-\t{started}", _HOST_SAVED, *healthy) == (0, _text(
        f"正在安裝推論引擎（risu prepare），開始時間 {when}", "正在執行：程序、模型與 Key 的檢查都通過。",
        _SAVED_LINE, _ENGINE_LINE, _GATEWAY_LINE,
    ), "")

    # 腳本沒有正常結束：不下其他結論；只有沒有檢查 Key 時給下一步。
    assert status(1, _HOST_SAVED, _CHANGED, _ENGINE_UP) == (
        1, _text("無法判斷狀態：查不出服務是否正在執行。", _SAVED_LINE, _ENGINE_LINE), ""
    )
    assert status(2, _HOST_SAVED, _ENGINE_UP, "check\tsaved\tprocess\tfail\tstopped\tgateway") == (
        1, _text("無法判斷狀態：檢查沒有做完。", "Gateway 沒有在執行。", _SAVED_LINE, _ENGINE_LINE), ""
    )
    assert status(1, _HOST_SAVED, _CHANGED, _GATEWAY_UP, _PROCESS_OK, opened) == (
        1, _text("無法判斷狀態：檢查沒有做完。", open_line, _SAVED_LINE, _GATEWAY_LINE, stop), ""
    )
    assert status(1, _ENGINE_UP) == (1, "", "")
    # 以 0 結束而沒有回報保存的設定，也沒有檢查結果：檢查沒有做完；回報過的照樣說出。
    assert status(0, _ENGINE_UP) == (1, _text("無法判斷狀態：檢查沒有做完。", _ENGINE_LINE), "")
    # 有檢查結果，卻看不懂保存的設定：檢查沒有做完；仍說出原因，也不漏掉沒有檢查 Key 的 Gateway。
    unread = "saved\tllama.cpp\tclass-llm\t/m/a.gguf\t8192\tNone"
    incomplete = "無法判斷狀態：檢查沒有做完。"
    checks = [_PROCESS_OK, "check\tsaved\tmodel\tfail\tparallel\tNone\t2"]
    for code in (0, 1):
        assert status(code, unread, _INTACT, _GATEWAY_UP, *checks, _KEY_OK) == (
            1, _text(f"RISU-FACT\t{unread}", incomplete, "parallel：已保存 None；執行中 2", _GATEWAY_LINE), ""
        )
        assert status(code, unread, _INTACT, _GATEWAY_UP, *checks, opened) == (1, _text(
            f"RISU-FACT\t{unread}", incomplete, "parallel：已保存 None；執行中 2", open_line, _GATEWAY_LINE,
            "先停止服務：risu stop gpu",
        ), "")
    # 指令沿用這次給的 --engine：兩種部署並存時，沒有它的 stop 會被拒絕。
    code, out, _ = _script_ends(capsys, "status gpu --engine vllm", 0, unread, _GATEWAY_UP, *checks, opened)
    assert (code, out.splitlines()[-1]) == (1, "先停止服務：risu stop gpu --engine vllm")


def test_the_other_commands_name_a_check_that_did_not_pass_when_it_arrives(capsys):
    lines = [
        "check\trequested\tmodel\tfail\tcontext\t4096\t8192",
        "check\tsaved\tprocess\tpass",
        "check\tsaved\tmodel\tunknown\tnot-asked",
        "check\tsaved\tkey\tunknown\tnot-asked",
        "check\tearlier\tprocess\tfail\tstopped\tgateway",
    ]
    named = _text(
        "模型檢查沒有通過：context：這次要求 4096；執行中 8192",
        "恢復原本的設定後，程序檢查沒有通過：Gateway 沒有在執行。",
    )
    for command in ("deploy", "switch", "restart"):
        stream = _Stream(_parser().parse_args([command, "gpu"]))
        with closing(stream):
            for line in lines:
                stream("stdout", f"RISU-FACT\t{line}\n")
        assert (stream.refused, tuple(capsys.readouterr())) == (False, ("", named)), command
    assert _script_ends(capsys, "restart gpu", 1, *lines) == (1, "", named + "看原因與下一步：risu status gpu\n")
    assert _script_ends(capsys, "restart gpu", 0) == (0, "\n要顯示 API Key：risu key gpu\n", "")
    assert _script_ends(capsys, "stop gpu", 0) == (0, "", "")

    # verify 寫到 stdout；沒有通過時只為開著的 Gateway、不能用的 Key 檔與沒有在執行的服務加下一步，引擎取自保存的設定。
    saved = "saved\tvllm\tclass-llm\t/m/dir\t8192\t2"
    wrong = "check\tsaved\tkey\tfail\tvalid\t401"
    opened = "check\tsaved\tkey\topen\tmodels\tnone\t200"
    key_file = "check\tsaved\tkey\tfail\tkey-file\t/w/api-key.txt"
    wrong_line = "Key 檢查沒有通過：帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 401。"
    open_line = "Key 檢查沒有通過：Gateway 沒有檢查 API Key：沒有帶 Key 的模型清單請求得到 HTTP 200，不是 401。"
    file_line = "Key 檢查沒有通過：API Key 檔不存在、讀不到或內容不能用：/w/api-key.txt"
    assert _script_ends(capsys, "verify gpu", 1, saved, wrong) == (1, _text(wrong_line), "")
    assert _script_ends(capsys, "verify gpu", 1, saved, key_file, opened) == (
        1, _text(file_line, open_line, "先停止服務：risu stop gpu --engine vllm"), ""
    )
    assert _script_ends(capsys, "verify gpu", 1, saved, key_file) == (
        1, _text(file_line, "重新啟動：risu restart gpu --engine vllm"), ""
    )
    # Key 檔不存在或是空的：restart 會建立新的 Key，給這個指令時一併說明。
    missing = "check\tsaved\tkey\tfail\tkey-missing\t/w/api-key.txt"
    missing_line = "Key 檢查沒有通過：API Key 檔不存在或是空的：/w/api-key.txt"
    assert _script_ends(capsys, "verify gpu", 1, saved, missing) == (1, _text(
        missing_line,
        "找得回原本的 API Key 檔時，先恢復它，再看一次：risu status gpu --engine vllm",
        "找不回來時才重新啟動，會建立新的 Key，先前發出的 Key 全部失效：risu restart gpu --engine vllm",
    ), "")
    assert _script_ends(capsys, "verify gpu", 1, saved, missing, opened) == (
        1, _text(missing_line, open_line, "先停止服務：risu stop gpu --engine vllm"), ""
    )
    # 兩個服務都沒有在執行：重新啟動。只有一個，或別的程式占用 port：下一步由 status 決定，它也看保存的檔案。
    # 開著的 Gateway 與不能用的 Key 檔在它們之前。
    stopped = "check\tsaved\tprocess\tfail\tstopped\tgateway"
    stopped_line = "程序檢查沒有通過：Gateway 沒有在執行。"
    both = ["check\tsaved\tprocess\tfail\tstopped\tengine", stopped]
    both_lines = ["程序檢查沒有通過：推論引擎沒有在執行。", stopped_line]
    look = "看原因與下一步：risu status gpu --engine vllm"
    assert _script_ends(capsys, "verify gpu", 1, saved, *both) == (
        1, _text(*both_lines, "重新啟動：risu restart gpu --engine vllm"), ""
    )
    assert _script_ends(capsys, "verify gpu", 1, saved, stopped) == (1, _text(stopped_line, look), "")
    assert _script_ends(capsys, "verify gpu", 1, saved, stopped, opened) == (
        1, _text(stopped_line, open_line, "先停止服務：risu stop gpu --engine vllm"), ""
    )
    assert _script_ends(capsys, "verify gpu", 1, saved, stopped, missing) == (1, _text(
        stopped_line, missing_line,
        "找得回原本的 API Key 檔時，先恢復它，再看一次：risu status gpu --engine vllm",
        "找不回來時才重新啟動，會建立新的 Key，先前發出的 Key 全部失效：risu restart gpu --engine vllm",
    ), "")
    foreign = "check\tsaved\tprocess\tfail\tforeign\t18080\t7\tcaddy"
    assert _script_ends(capsys, "verify gpu", 1, saved, *both, foreign) == (
        1, _text(*both_lines, "程序檢查沒有通過：Port 18080 被別的程式占用：caddy（PID 7）。", look), ""
    )
    # 沒有做的檢查不說成沒有通過。
    assert _script_ends(capsys, "verify gpu", 1, saved, *lines[2:4]) == (1, "", "")
    assert _script_ends(capsys, "verify gpu", 0, saved, _PROCESS_OK, _MODEL_OK, _KEY_OK) == (0, "", "")


def test_a_refused_restart_says_how_to_reload_the_model(capsys):
    first = "要重新啟動推論引擎，而它需要的檔案和載入時不同，或不在。"
    untouched = "這次的 restart 沒有執行，主機上沒有任何變更。"
    changed = "different\tchanged\tintact\trunning\t--model-path\t/m/a.gguf"
    # 引擎取自保存的設定。
    assert _script_ends(capsys, "restart gpu -p 2222", 1, _HOST_SAVED, changed) == (1, "", _text(
        first,
        "已保存的模型檔，大小或修改時間和載入時不同。switch 會載入這個路徑現在的檔案。",
        "先停止服務：risu stop gpu -p 2222 --engine llama.cpp",
        "重新載入模型：risu switch gpu -p 2222 --engine llama.cpp --model-path /m/a.gguf",
        untouched,
    ))
    # 沒有看得懂的保存設定時，引擎取自這次給的。
    gone = "different\tintact\tmissing\tstopped\t--repo\tr/m\t--file\ta.gguf\t--revision\tc0"
    assert _script_ends(capsys, "restart gpu --engine vllm", 1, gone) == (1, "", _text(
        first,
        "已保存的推論引擎程式不在或不能執行，switch 會使用現在安裝的那一個。",
        "沒有安裝的話先執行：risu prepare gpu --engine vllm",
        "重新載入模型：risu switch gpu --engine vllm --repo r/m --file a.gguf --revision c0",
        untouched,
    ))


def test_a_failed_restart_says_the_next_step(capsys):
    saved = "saved\tvllm\tclass-llm\t/m/dir\t8192\t2"
    stopped = ("service\tengine\tstopped\t18080\t", "service\tgateway\tstopped\t18081\t")
    listening = (_ENGINE_UP, _GATEWAY_UP)
    empty = "check\tsaved\treply\tfail\tempty"
    foreign = "check\tsaved\tprocess\tfail\tforeign\t18080\t7\tcaddy"
    target = "gpu -p 2222 --engine vllm"
    restart, verify = f"重新啟動：risu restart {target}", f"再確認一次：risu verify {target}"
    look = f"看原因與下一步：risu status {target}"
    for lines, step in (
        (stopped, restart),
        ((empty, *stopped), restart),
        ((empty, *listening), verify),
        ((foreign, *stopped), look),
        (listening, look),
        ((empty, _ENGINE_UP, stopped[1]), look),
        ((stopped[0],), look),
    ):
        code, out, err = _script_ends(capsys, "restart gpu -p 2222", 1, saved, *lines)
        assert (code, out, err.splitlines()[-1]) == (1, "", step), lines
    # 沒有回報保存的設定時，引擎取自這次給的；沒給就不帶。
    assert _script_ends(capsys, "restart gpu --engine llama.cpp", 1, *stopped) == (
        1, "", "重新啟動：risu restart gpu --engine llama.cpp\n",
    )
    assert _script_ends(capsys, "restart gpu", 1) == (1, "", "看原因與下一步：risu status gpu\n")
    # 被拒絕的 restart 沒有下一步。
    code, out, err = _script_ends(capsys, "restart gpu", 1, "busy\tswitch\tclassic\t1766480000")
    assert err.splitlines()[-1] == "這次的 restart 沒有執行，主機上沒有任何變更。", err


def test_every_reason_of_a_check_has_its_own_sentence(capsys):
    named = {"process": "程序檢查", "model": "模型檢查", "key": "Key 檢查", "reply": "回覆檢查"}
    for when, values, sentence in (
        ("saved", "process\tfail\tstopped\tengine", "推論引擎沒有在執行。"),
        ("saved", "process\tfail\tstopped\tgateway", "Gateway 沒有在執行。"),
        ("saved", "process\tfail\tsilent\tengine\t18080", "推論引擎有程序，但沒有在監聽 port 18080。"),
        ("saved", "process\tfail\tsilent\tgateway\t18081", "Gateway 有程序，但沒有在監聽 port 18081。"),
        ("saved", "process\tfail\tforeign\t18080\t\t", "Port 18080 被別的程式占用，這台主機沒有顯示是哪個程式。"),
        ("saved", "process\tfail\tforeign\t18081\t7\tcaddy", "Port 18081 被別的程式占用：caddy（PID 7）。"),
        ("saved", "model\tfail\tengine\tllama.cpp\tvllm", "引擎：已保存 llama.cpp；執行中 vllm"),
        ("saved", "model\tfail\tname\ta\tb\x1b[31mc", "名稱：已保存 a；執行中 bc"),
        ("saved", "model\tfail\tpath\t/m/a\t/m/b", "模型：已保存 /m/a；執行中 /m/b"),
        ("requested", "model\tfail\tcontext\t8192\t4096", "context：這次要求 8192；執行中 4096"),
        ("requested", "model\tfail\tparallel\t2\t1", "parallel：這次要求 2；執行中 1"),
        ("saved", "model\tno-answer\ttimeout", "推論引擎沒有回答模型的查詢。"),
        ("saved", "model\tno-answer\tbusy\t503", "推論引擎以 HTTP 503 回應模型清單的查詢。"),
        ("saved", "model\tunknown\thttp\t500", "推論引擎以 HTTP 500 回應，無法得知載入的模型。"),
        ("saved", "model\tunknown\tformat", "看不懂推論引擎的回答，無法得知載入的模型。"),
        ("saved", "model\tunknown\tkey-refused\t403",
         "推論引擎不接受 API Key 檔現在的 Key（HTTP 403），無法得知載入的模型。"),
        ("saved", "model\tunknown\tkey-file", "API Key 檔不能用，所以沒有問推論引擎載入的模型。"),
        ("saved", "model\tunknown\tinternal-key\tmissing", "vLLM 的內部金鑰檔不在，無法得知載入的模型。"),
        ("saved", "model\tunknown\tinternal-key\tunusable", "vLLM 的內部金鑰檔不能用，無法得知載入的模型。"),
        ("saved", "model\tunknown\tinternal-key\trefused", "vLLM 不接受內部金鑰檔現在的金鑰，無法得知載入的模型。"),
        ("saved", "key\topen\tmodels\twrong\t403",
         "Gateway 沒有檢查 API Key：帶錯誤 Key 的模型清單請求得到 HTTP 403，不是 401。"),
        ("saved", "key\topen\tchat\tnone\t200",
         "Gateway 沒有檢查 API Key：沒有帶 Key 的對話請求得到 HTTP 200，不是 401。"),
        ("saved", "key\tno-answer\tunconfirmed", "Gateway 沒有回應測試用的請求，無法確認它有沒有檢查 API Key。"),
        ("saved", "key\tno-answer\ttimeout", "檢查 API Key 的請求沒有得到回應。"),
        ("saved", "key\tno-answer\tbusy\t504", "Gateway 以 HTTP 504 回應模型清單的查詢。"),
        ("saved", "key\tfail\tengine\t503", "推論引擎以 HTTP 503 回應，無法確認它會不會拒絕錯誤的 Key。"),
        ("saved", "key\tfail\tengine\t400", "推論引擎沒有以 401 或 403 拒絕錯誤的 Key（HTTP 400）。"),
        ("saved", "key\tfail\tvalid\t403", "帶著 API Key 檔現在的 Key 查詢模型清單，Gateway 回應 HTTP 403。"),
        ("saved", "key\tfail\toutside\t/m\x1b[31metrics\t200",
         "/metrics 不是 API 的路徑，Gateway 卻回應 HTTP 200，不是 404。"),
        ("saved", "key\tfail\tkey-file\t/w/api\x07-key.txt", "API Key 檔不存在、讀不到或內容不能用：/w/api-key.txt"),
        ("saved", "key\tfail\tkey-missing\t/w/api\x07-key.txt", "API Key 檔不存在或是空的：/w/api-key.txt"),
        ("saved", "reply\tfail\tempty", "模型的回覆是空的。"),
        ("saved", "reply\tfail\treasoning", "模型在 512 tokens 內只給了推理文字，沒有給出回答。請換另一個模型。"),
        ("saved", "reply\tfail\tformat", "看不懂模型的回覆。"),
        ("saved", "reply\tfail\thttp\t500", "對話請求得到 HTTP 500。"),
        ("saved", "reply\tfail\ttimeout", "對話請求沒有得到完整的回應。"),
    ):
        said = f"{named[values.partition(chr(9))[0]]}沒有通過：{sentence}\n"
        assert _script_ends(capsys, "verify gpu", 0, f"check\t{when}\t{values}") == (0, said, ""), values
