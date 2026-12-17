"""Running a slow child process with a short timeout."""
import subprocess
import sys


def run_job():
    command = [sys.executable, "-c", "import time; time.sleep(1)"]
    return subprocess.run(command, timeout=5)


def main():
    run_job()
    print("job finished")


main()
