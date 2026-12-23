"""默认只准备材料。面板收到启动指令或使用 --platform 时才加载浏览器。"""
import sys


def main() -> int:
    if sys.argv[1:2] == ["harness"]:
        from src.harness.cli import main as harness
        return harness(sys.argv[2:])
    if sys.argv[1:2] == ["panel"]:
        from src.panel.server import serve
        serve(sys.argv[2:])
        return 0
    if sys.argv[1:2] == ["plan"]:
        from src.daily_plan import plan
        plan(args=sys.argv[2:], prog_name="main.py plan")
        return 0
    if len(sys.argv) > 1 and (sys.argv[1] == "--platform" or sys.argv[1].startswith("--platform=")):
        from src.live_cli import main as live
        live()
        return 0

    from prepare_jobs import main as prepare
    return prepare()


if __name__ == "__main__":
    raise SystemExit(main())
