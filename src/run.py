# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "numpy>=2"]
# ///
import subprocess
import sys

def main():
    if sys.argv[1:2] == ["workflow"]:
        import argparse
        from strata import workflow
        parser = argparse.ArgumentParser(prog="strata workflow")
        workflow.configure(parser)
        return workflow.run(parser.parse_args(sys.argv[2:]))
    from strata import pipeline
    return pipeline.main()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("调度中断。请先运行 status 检查保留的证据。")
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"未完成，未放行。{exc}")
