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
