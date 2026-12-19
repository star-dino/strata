# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "numpy>=2"]
# ///
import subprocess
import sys

from strata.pipeline import main


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("调度中断。请先运行 status 检查保留的证据。")
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"未完成，未放行。{exc}")
