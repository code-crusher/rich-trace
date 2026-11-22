"""Tests for Console.input with readline, on a pseudo terminal.

The bug in https://github.com/Textualize/rich/issues/4135 is that readline
doesn't know the width of the prompt printed by the console: when the cursor
is moved within the line, readline redraws from the column where it thinks
the line starts (the beginning of the row), overwriting the prompt.

Each test runs the prompt in a child process on a pty, so readline is active
regardless of whether the test runner itself has a terminal. The output of
the child is rendered on a virtual screen, which is compared with the
expected display.

"""

import os
import pty
import sys
import time

import pytest

pyte = pytest.importorskip("pyte")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="pty and readline are POSIX features"
)

WIDTH = 80
HEIGHT = 24

# The child runs on the pty, and restores the streams that the test runner
# may have replaced (e.g. pytest's capture) before importing rich.
CHILD_SCRIPT = """
import os
import sys

sys.stdin = sys.__stdin__
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__

import readline  # noqa

from rich.console import Console

console = Console(width={width}, force_terminal=True)
result = console.input("[prompt]What is your name[/prompt] [cyan](foo)[/cyan]: ")
os.write(1, ("\\nRESULT:" + repr(result) + "\\n").encode())
os._exit(0)
"""

PROMPT_LINE = "What is your name (foo): "


def run(script: str, keys: str) -> tuple[list[str], str]:
    """Run a script in a child process on a pty, and return the display and result.

    Args:
        script (str): A Python script to run in the child process.
        keys (str): Keys to type in the pseudo terminal.

    Returns:
        tuple[list[str], str]: Lines visible on the screen, and the RESULT.
    """
    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover
        os.environ["TERM"] = "xterm-256color"
        exec(compile(script, "<child>", "exec"), {"__name__": "__child__"})
        os._exit(1)

    output = b""
    try:
        time.sleep(0.5)
        for key in keys:
            os.write(fd, key.encode())
            time.sleep(0.2)
            try:
                os.set_blocking(fd, False)
                chunk = os.read(fd, 65536)
            except OSError:
                continue
            if chunk:
                output += chunk
        deadline = time.time() + 3
        while time.time() < deadline:
            try:
                os.set_blocking(fd, False)
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                time.sleep(0.1)
                continue
            except OSError:
                break
            if not chunk:
                break
            output += chunk
    finally:
        os.close(fd)
        os.waitpid(pid, 0)

    screen = pyte.Screen(WIDTH, HEIGHT)
    pyte.ByteStream(screen).feed(output)
    display = [line.rstrip() for line in screen.display if line.strip()]
    result = ""
    if b"RESULT:" in output:
        result = output.split(b"RESULT:")[1].split(b"\r\n")[0].decode()
    return display, result


def test_input_prompt_survives_cursor_movement() -> None:
    """The prompt is not overwritten when the cursor moves within the line."""
    # type "abc", move the cursor left twice, type "XY", press enter
    display, result = run(CHILD_SCRIPT.format(width=WIDTH), "abc\x1b[D\x1b[DXY\n")

    assert result == "'aXYbc'"
    assert display[0] == f"{PROMPT_LINE}aXYbc"


def test_input_prompt_survives_home_key() -> None:
    """The prompt is not overwritten when the cursor moves to the start of the line."""
    # type "abc", home (readline's Ctrl-A), type "Z", press enter
    display, result = run(CHILD_SCRIPT.format(width=WIDTH), "abc\x01Z\n")

    assert result == "'Zabc'"
    assert display[0] == f"{PROMPT_LINE}Zabc"


def test_input_wrapped_line() -> None:
    """A line that doesn't fit on the row is still read correctly, without
    garbling the display."""
    text = "0123456789" * 8  # longer than the terminal width
    display, result = run(CHILD_SCRIPT.format(width=WIDTH), text + "\n")

    assert result == f"'{text}'"
    # whether readline wraps or scrolls the line horizontally, the display
    # must not contain escape codes or marker bytes
    for line in display:
        assert "\x1b" not in line
        assert "\x01" not in line
        assert "\x02" not in line


def test_input_no_markers() -> None:
    """The \\x01/\\x02 markers are consumed by readline, and never reach the
    terminal."""
    pid, fd = pty.fork()
    output = b""
    if pid == 0:  # pragma: no cover
        os.environ["TERM"] = "xterm-256color"
        exec(
            compile(CHILD_SCRIPT.format(width=WIDTH), "<child>", "exec"),
            {"__name__": "__child__"},
        )
        os._exit(1)
    try:
        time.sleep(0.5)
        os.write(fd, b"abc\n")
        time.sleep(1.5)
        try:
            os.set_blocking(fd, False)
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                output += chunk
        except OSError:
            pass
    finally:
        os.close(fd)
        os.waitpid(pid, 0)

    assert b"\x01" not in output
    assert b"\x02" not in output
    assert b"What is your name" in output
    assert b"RESULT:'abc'" in output


def test_input_without_readline() -> None:
    """Without readline, the console displays the prompt itself."""
    script = CHILD_SCRIPT.format(width=WIDTH).replace("import readline  # noqa\n", "")
    display, result = run(script, "abc\n")

    assert result == "'abc'"
    assert display[0] == f"{PROMPT_LINE}abc"
