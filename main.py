"""默认只准备材料。仅显式 --platform 入口加载真实浏览器和旧版模型依赖。"""
import sys


def main() -> int:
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
