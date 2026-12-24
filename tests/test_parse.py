import time
from contextlib import closing

import pytest

from risu.cli import _parser, _Stream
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
    ):
        assert _deploy_shows(capsys, [], values) == (f"RISU-FACT\t{values}\n", ""), values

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
