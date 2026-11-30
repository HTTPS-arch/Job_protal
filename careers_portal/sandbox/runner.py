
import os
import signal
import subprocess
import sys

TIMEOUT_SECONDS = 5
MAX_OUTPUT_BYTES = 64 * 1024


def execute_code(code):
    process = None

    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )

        try:
            stdout, stderr = process.communicate(
                timeout=TIMEOUT_SECONDS
            )

        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()

            return {
                "status": "timeout",
                "output": stdout[:MAX_OUTPUT_BYTES].decode(
                    "utf-8", errors="replace"
                ),
                "error": f"Execution exceeded {TIMEOUT_SECONDS} seconds.",
            }

        return {
            "status": "completed" if process.returncode == 0 else "error",
            "output": stdout[:MAX_OUTPUT_BYTES].decode(
                "utf-8", errors="replace"
            ),
            "error": stderr[:MAX_OUTPUT_BYTES].decode(
                "utf-8", errors="replace"
            ),
            "return_code": process.returncode,
        }

    except Exception as exc:
        return {
            "status": "error",
            "output": "",
            "error": str(exc),
        }


if __name__ == "__main__":
    submitted_code = "import time; time.sleep(10)"
    print(execute_code(submitted_code))
