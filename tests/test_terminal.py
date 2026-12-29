import asyncio
import json

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from research_system.models import SourceRecord
from research_system.research import ResearchProgress
from research_system.terminal import ResearchTerminal
from research_system.workspace import Workspace


class ScreenOutput(DummyOutput):
    def get_size(self):
        return Size(rows=28, columns=65)


def test_terminal_wheel_scrolls_wrapped_transcript_only(tmp_path):
    async def scenario():
        with create_pipe_input() as keys:
            terminal = ResearchTerminal(Workspace(tmp_path), input=keys, output=ScreenOutput())
            terminal.composer.buffer.history.append_string("previous prompt")
            transcript = "".join(str(row).ljust(65, "x") for row in range(60)) + "end"
            terminal._set_transcript(transcript)
            rendered = asyncio.Event()
            terminal.app.after_render += lambda _: rendered.set()
            task = asyncio.create_task(terminal.app.run_async())

            def wheel(window, direction):
                frame = terminal.app.renderer.last_rendered_screen
                area = frame.visible_windows_to_write_positions[window]
                keys.send_text(f"\x1b[<{direction};{area.xpos + 1};{area.ypos + 1}M")

            def top_row():
                frame = terminal.app.renderer.last_rendered_screen
                area = frame.visible_windows_to_write_positions[terminal.transcript.window]
                return "".join(frame.data_buffer[area.ypos][col].char for col in range(2))

            async def redraw(action):
                rendered.clear()
                action()
                await asyncio.wait_for(rendered.wait(), 3)

            try:
                await asyncio.wait_for(rendered.wait(), 3)
                transcript_window = terminal.transcript.window
                composer = terminal.composer.window
                bottom = int(top_row())
                await redraw(lambda: wheel(composer, 64))
                assert terminal.composer.text == ""
                assert int(top_row()) == bottom

                await redraw(lambda: wheel(transcript_window, 64))
                assert int(top_row()) == bottom - 3
                assert terminal.composer.text == ""
                await redraw(lambda: terminal._append("New response"))
                assert int(top_row()) == bottom - 3

                draft = "draft-" + "x" * 300
                await redraw(lambda: keys.send_text(draft))
                cursor = terminal.composer.buffer.cursor_position
                draft_scroll = composer.vertical_scroll, composer.vertical_scroll_2
                before = top_row()
                for direction in (64, 65):
                    await redraw(lambda: wheel(composer, direction))
                    assert terminal.composer.text == draft
                    assert terminal.composer.buffer.cursor_position == cursor
                    assert (composer.vertical_scroll, composer.vertical_scroll_2) == draft_scroll
                    assert top_row() == before

                await redraw(lambda: wheel(transcript_window, 65))
                assert int(top_row()) == int(before) + 3
                assert terminal.composer.text == draft
            finally:
                keys.send_text("\x03")
                assert await asyncio.wait_for(task, 3) == 0

    asyncio.run(scenario())


def test_terminal_wraps_and_returns_home_from_saved_session(tmp_path):
    async def scenario():
        workspace = Workspace(tmp_path)
        run = workspace.create_run("Dreamer V3")
        workspace.write_manifest(run, [
            SourceRecord("Dreamer paper", "https://example.com", "arxiv", "sources/paper.md", "", "recorded"),
        ])
        (run.directory / "search.json").write_text(json.dumps({
            "catalog_pages_read": 5, "starting_pages_read": 1,
        }), encoding="utf-8")
        (run.directory / "derived/research-report.md").write_text("RAW REPORT", encoding="utf-8")

        async def wait_for(predicate):
            async with asyncio.timeout(3):
                while not predicate():
                    await asyncio.sleep(0.02)

        with create_pipe_input() as keys:
            terminal = ResearchTerminal(workspace, None, input=keys, output=ScreenOutput())

            def screen():
                frame = terminal.app.renderer.last_rendered_screen
                if frame is None:
                    return []
                return ["".join(frame.data_buffer[row][col].char for col in range(65))
                        for row in range(28)]

            task = asyncio.create_task(terminal.app.run_async())
            try:
                await wait_for(lambda: any("Orbis Indago" in row for row in screen()))
                prompt = "first-" + "x" * 70 + "-second"
                keys.send_text(prompt)
                await wait_for(lambda: any("-second" in row for row in screen()))
                rows = screen()
                assert next(i for i, row in enumerate(rows) if "-second" in row) > next(
                    i for i, row in enumerate(rows) if "first-" in row
                )
                assert terminal.composer.text == prompt

                keys.send_text("\x1b")
                await wait_for(lambda: not terminal.composer.text)
                keys.send_text("/session\r")
                await wait_for(lambda: any("Session history" in row for row in screen()))
                keys.send_text("\r")
                await wait_for(lambda: any("Saved 1 paper" in row for row in screen()))
                assert "Read 5 catalog result pages" in terminal.transcript.text
                assert "RAW REPORT" not in terminal.transcript.text
                assert all("Orbis Indago" not in row for row in screen())

                chat = terminal.transcript.text
                for command, title in (("/sources", "Sources"), ("/session", "Session"),
                                       ("/question", "Question"), ("/history", "Session history")):
                    keys.send_text(command + "\r")
                    await wait_for(lambda: any(row.strip() == title for row in screen()))
                    if command == "/session":
                        assert "\nStarted " in terminal.transcript.text
                    keys.send_text("\x1b")
                    await wait_for(lambda: terminal.transcript.text == chat)
                    assert terminal.active_run.run_id == run.run_id

                keys.send_text("\x1b")
                await wait_for(lambda: any("Orbis Indago" in row for row in screen()))
                assert not terminal.transcript.text
            finally:
                keys.send_text("\x03")
                assert await asyncio.wait_for(task, 3) == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("interrupt", [False, True])
def test_terminal_shows_live_work_and_elapsed_time(tmp_path, interrupt):
    async def scenario():
        release = asyncio.Event()

        async def collect(run, progress):
            progress(ResearchProgress("Planning the search.", "planning"))
            progress(ResearchProgress("Assigned arXiv.", "assignment"))
            progress(ResearchProgress("Trying another query.", "follow-up"))
            progress("Searching arXiv for related papers.")
            await release.wait()
            return "completed"

        with create_pipe_input() as keys:
            terminal = ResearchTerminal(Workspace(tmp_path), collect, input=keys, output=ScreenOutput())
            task = asyncio.create_task(terminal.app.run_async())
            try:
                async with asyncio.timeout(4):
                    keys.send_text("Dreamer V3\r")
                    while "Searching arXiv" not in terminal.transcript.text:
                        await asyncio.sleep(0.02)
                    assert "Working (" in terminal._working()[0][1]
                    assert "Esc to interrupt" in terminal._working()[0][1]
                    while True:
                        frame = terminal.app.renderer.last_rendered_screen
                        input_row = frame.visible_windows_to_write_positions[terminal.composer.window].ypos
                        rows = ["".join(frame.data_buffer[row][col].char for col in range(65))
                                for row in range(input_row)]
                        if any("Working (" in row for row in rows):
                            break
                        await asyncio.sleep(0.02)
                    assert "Working (" in rows[-3]
                    assert all(not row.strip() for row in rows[-2:])
                    for message, color in (
                        ("- Planning the search.", "8ab4f8"),
                        ("- Assigned arXiv.", "fb8c00"),
                        ("- Trying another query.", "b388ff"),
                        ("• Searching arXiv for related papers.", "ffffff"),
                    ):
                        row = next(i for i, line in enumerate(rows) if line.startswith(message))
                        style = terminal.app.style.get_attrs_for_style_str(frame.data_buffer[row][0].style)
                        assert style.color == color
                    if interrupt:
                        keys.send_text("\x1b")
                    else:
                        release.set()
                    label = "Interrupted after" if interrupt else "Worked for"
                    while label not in terminal.transcript.text:
                        await asyncio.sleep(0.02)
                    assert terminal.work_started is None
                    assert terminal.active_run is not None
            finally:
                keys.send_text("\x03")
                assert await asyncio.wait_for(task, 3) == 0

    asyncio.run(scenario())


def test_question_chat_shows_prompt_and_reading_order(tmp_path, monkeypatch):
    monkeypatch.setattr("research_system.cli.configured_model", lambda: None)

    async def scenario():
        workspace = Workspace(tmp_path)
        run = workspace.create_run("Dreamer V3")
        workspace.write_manifest(run, [
            SourceRecord("Mastering Diverse Domains through World Models", "https://arxiv.org/abs/2301.04104",
                         "arxiv", "sources/paper.md", "", "recorded"),
        ])
        workspace.write_context(run, [
            {"role": "user", "content": "What should I read first?"},
            {"role": "assistant", "kind": "derived_thinking", "content": "[sources/paper.md]\nRAW ABSTRACT"},
        ])
        with create_pipe_input() as keys:
            terminal = ResearchTerminal(workspace, input=keys, output=ScreenOutput())
            terminal._open_session(run)
            task = asyncio.create_task(terminal.app.run_async())

            async def wait_for(predicate):
                async with asyncio.timeout(5):
                    while not predicate():
                        await asyncio.sleep(0.02)

            try:
                keys.send_text("/question\r")
                await wait_for(lambda: terminal.panel == "Question")
                assert "› What should I read first?" in terminal.transcript.text
                assert "RAW ABSTRACT" not in terminal.transcript.text
                for prompt in ("Where do you recommend I start?", "Which source should I read first?"):
                    keys.send_text(prompt + "\r")
                    await wait_for(lambda: terminal.session.messages[-1].get("role") == "assistant"
                                   and terminal.session.messages[-2]["content"] == prompt
                                   and terminal.work_started is None)
                    assert "› " + prompt in terminal.transcript.text
                    assert "starting order based on the saved source list" in terminal.transcript.text
                    assert "Mastering Diverse Domains" in terminal.transcript.text
                    assert terminal.panel == "Question"
                keys.send_text("\x1b")
                await wait_for(lambda: terminal.panel is None)
                assert "› Where do you recommend I start?" in terminal.transcript.text
            finally:
                keys.send_text("\x03")
                assert await asyncio.wait_for(task, 3) == 0

    asyncio.run(scenario())
