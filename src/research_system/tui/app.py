"""Full-screen research terminal."""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime
from importlib.metadata import version
from functools import lru_cache
from time import monotonic

from prompt_toolkit.application import Application
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, Dimension, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor, Processor, Transformation
from prompt_toolkit.layout.containers import WindowAlign
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import TextArea

from ..cli import COMMANDS, ResearchChat, command_help
from ..session.conversation import is_legacy_excerpt, question_text


TERMINAL_COMMANDS = {"/history": "Browse saved research sessions", **COMMANDS}


def chat_entry(message):
    text = message.get("content", "")
    if not text or message.get("role") not in {"user", "assistant"}:
        return ""
    if message["role"] == "user":
        return "› " + question_text(text)
    if is_legacy_excerpt(text):
        return "• An earlier reply contained a source excerpt. Ask the question again for a fresh answer."
    return "• " + text


class TranscriptStyle(Processor):
    def __init__(self, terminal):
        self.terminal = terminal

    def apply_transformation(self, ti):
        category = self.terminal.transcript_styles.get(ti.lineno)
        if category is None:
            return Transformation(ti.fragments)
        return Transformation([
            (f"{style} class:progress-{category}", text) for style, text in ti.fragments
        ])


def elapsed_label(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s" if minutes else (f"{seconds}s" if seconds else "<1s")


def session_age(run):
    try:
        created = datetime.fromisoformat(run.created_at)
    except ValueError:
        return ""
    seconds = max(0, int((datetime.now(created.tzinfo) - created).total_seconds()))
    for unit, interval in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= interval:
            return f"{seconds // interval}{unit} ago"
    return "just now"


def research_summary(workspace, run):
    try:
        stats = json.loads((run.directory / "search.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stats = {}
    records = [source for source in workspace.read_sources(run)
               if source.status in {"downloaded", "recorded"}]
    papers = sum(source.source_type in {"arxiv", "nature", "openalex", "pdf"} for source in records)
    repositories = sum(source.source_type == "github" for source in records)
    other = len(records) - papers - repositories
    lines = [f"Saved {papers} paper records  ·  {repositories} repositories  ·  {other} other sources"]
    if "catalog_pages_read" in stats:
        lines.append(
            f"Read {stats['catalog_pages_read']} catalog result pages"
            f"  ·  {stats['starting_pages_read']} starting pages"
        )
    if stats.get("unresolved"):
        lines.append("Unresolved searches: " + ", ".join(stats["unresolved"]))
    lines.append("Use /sources to inspect the records.")
    return "\n".join(lines)


@lru_cache(maxsize=32)
def _orb(columns, rows):
    """Draw a dotted planet and tilted orbit using Braille cells."""
    size = min(18, rows, columns // 2)
    if size < 5:
        return ""
    width = size * 2
    dots = ((1, 8), (2, 16), (4, 32), (64, 128))
    lines = []
    for row in range(size):
        line = []
        for column in range(width):
            mask = 0
            for dy in range(4):
                for dx in range(2):
                    x = (column * 2 + dx + 0.5) / (width - 1) - 1
                    y = (row * 4 + dy + 0.5) / (2 * size - 1) - 1
                    radius = x * x + y * y
                    u, v = 0.9 * x - 0.435 * y, 0.435 * x + 0.9 * y
                    ring = (u / 1.06) ** 2 + (v / 0.35) ** 2
                    band = abs(math.sin(11 * (y + 0.18 * x * x))) > 0.39
                    planet = radius < 0.54 and (radius > 0.47 or band)
                    if planet or (0.89 < ring < 1.11 and (v > 0 or radius > 0.54)):
                        mask |= dots[dy][dx]
            line.append(chr(0x2800 + mask) if mask else " ")
        lines.append("".join(line))
    return "\n".join(lines)


class TranscriptWindow(Window):
    """Scroll by visible rows, including rows within a wrapped paragraph."""

    scroll_position: tuple[int, int] | None = None

    @staticmethod
    def _move_rows(content, width, position, rows):
        line, wrapped_row = position
        wrapped_row = min(wrapped_row, content.get_height_for_line(line, width, None) - 1)
        while rows < -wrapped_row and line > 0:
            rows += wrapped_row + 1
            line -= 1
            wrapped_row = content.get_height_for_line(line, width, None) - 1
        while line < content.line_count - 1:
            height = content.get_height_for_line(line, width, None)
            if wrapped_row + rows < height:
                break
            rows -= height - wrapped_row
            line += 1
            wrapped_row = 0
        height = content.get_height_for_line(line, width, None)
        return line, max(0, min(wrapped_row + rows, height - 1))

    def _bottom(self, content, width, height):
        last_line = content.line_count - 1
        last_row = content.get_height_for_line(last_line, width, None) - 1
        return self._move_rows(content, width, (last_line, last_row), 1 - height)

    def _scroll(self, ui_content: UIContent, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            return
        if self.scroll_position is None and not self._cursor_at_end():
            super()._scroll(ui_content, width, height)
            return
        bottom = self._bottom(ui_content, width, height)
        position = bottom if self.scroll_position is None else min(self.scroll_position, bottom)
        position = self._move_rows(ui_content, width, position, 0)
        self.vertical_scroll, self.vertical_scroll_2 = position

    def _cursor_at_end(self):
        buffer = self.content.buffer
        return buffer.cursor_position == len(buffer.text)

    def scroll_by(self, rows):
        info = self.render_info
        if info is None or info.window_width <= 0 or info.window_height <= 0:
            return
        content, width = info.ui_content, info.window_width
        bottom = self._bottom(content, width, info.window_height)
        position = self.scroll_position
        if position is None:
            position = bottom if self._cursor_at_end() else (self.vertical_scroll, self.vertical_scroll_2)
        if bottom == (0, 0):
            return
        position = self._move_rows(content, width, min(position, bottom), rows)
        if rows > 0 and position >= bottom:
            self.scroll_position = None
            buffer = self.content.buffer
            buffer.cursor_position = len(buffer.text)
        else:
            self.scroll_position = min(position, bottom)

    def _mouse_handler(self, event: MouseEvent):
        if event.event_type == MouseEventType.SCROLL_UP:
            self.scroll_by(-3)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            self.scroll_by(3)
        else:
            return super()._mouse_handler(event)


class ComposerWindow(Window):
    def _mouse_handler(self, event: MouseEvent):
        if event.event_type in {MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN}:
            return None
        return super()._mouse_handler(event)


class ResearchTerminal:
    def __init__(self, workspace, collect=None, *, use_paperqa=False, trace=False, **terminal_io):
        self.workspace = workspace
        self.collect = collect
        self.use_paperqa = use_paperqa
        self.trace = trace
        self.session = None
        self.active_run = None
        self.history = None
        self.history_index = 0
        self.panel = None
        self.chat_view = None
        self.question_start = 0
        self.task = None
        self.work_started = None
        self.searching = False
        self.status = "Research"
        self.selected = 0
        self.dismissed = False
        self.version = version("research-system")

        self.transcript_styles = {}
        self.transcript = TextArea(
            read_only=True, focusable=False, input_processors=[TranscriptStyle(self)],
        )
        self.transcript.window = TranscriptWindow(
            content=self.transcript.control, height=Dimension(min=1), wrap_lines=True,
            style="class:transcript",
        )
        self.composer = TextArea(
            multiline=True, prompt=" › ",
            read_only=Condition(lambda: self.history is not None or self.panel not in {None, "Question"}),
        )
        self.composer.window = ComposerWindow(
            content=self.composer.control, height=Dimension(min=1, max=4),
            dont_extend_height=True, wrap_lines=True,
        )
        self.composer.control.input_processors.append(ConditionalProcessor(
            AfterInput(self._placeholder, style="class:muted"),
            filter=Condition(lambda: not self.composer.text),
        ))
        self.composer.buffer.on_text_changed += self._input_changed

        empty = Condition(lambda: not self.transcript.text)
        artwork = Window(
            FormattedTextControl(self._artwork), align=WindowAlign.CENTER,
            height=self._artwork_height, wrap_lines=False,
        )
        # Let the terminal emulator own mouse selection in real sessions so
        # transcript text can be selected and copied normally. Test inputs
        # still use prompt-toolkit mouse events for scrolling coverage.
        mouse_support = terminal_io.get("input") is not None
        self.app = Application(
            full_screen=True,
            mouse_support=mouse_support,
            layout=Layout(HSplit([
                Window(height=1),
                Window(FormattedTextControl(self._header), height=2),
                ConditionalContainer(HSplit([Window(), artwork, Window()]), filter=empty),
                ConditionalContainer(self.transcript, filter=~empty),
                ConditionalContainer(
                    Window(FormattedTextControl(self._menu), height=lambda: len(self._choices())),
                    filter=Condition(lambda: bool(self._choices())),
                ),
                Window(height=1),
                ConditionalContainer(
                    HSplit([Window(FormattedTextControl(self._working), height=1), Window(height=1)]),
                    filter=Condition(lambda: self.work_started is not None),
                ),
                self.composer,
                Window(height=1),
                Window(FormattedTextControl(self._footer), height=2),
            ]), focused_element=self.composer),
            key_bindings=self._bindings(),
            style=Style.from_dict({
                "muted": "#777777",
                "art": "#555555",
                "accent": "#5db4ec",
                "selected": "reverse",
                "brand": "bold",
                "transcript": "#ffffff",
                "progress-planning": "#8ab4f8",
                "progress-assignment": "#fb8c00",
                "progress-follow-up": "#b388ff",
            }),
            **terminal_io,
        )

    def _header(self):
        if self.panel:
            return [("class:brand", f"  {self.panel}")]
        if self.history is not None:
            return [("class:brand", "  Session history")]
        if self.active_run:
            return [("class:brand", f"  {self.active_run.title}")]
        return [
            ("class:brand", "  >_ Orbis Indago "),
            ("class:muted", f"(v{self.version})\n     {self.workspace.root}"),
        ]

    def _artwork(self):
        size = self.app.output.get_size()
        return [("class:art", _orb(size.columns, self._artwork_height()))]

    def _artwork_height(self):
        return max(0, min(18, self.app.output.get_size().rows - 12 - len(self._choices())))

    def _footer(self):
        back = "chat" if self.active_run else "home"
        if self.history is not None:
            hints = f"↑↓ select  ·  Enter open  ·  Esc {back}"
        elif self.panel:
            hints = f"Esc {back}"
        elif self.work_started is not None:
            hints = "PgUp / PgDn scroll  ·  Ctrl+C exit"
        elif self.active_run:
            hints = "/ commands  ·  Esc home  ·  Ctrl+C exit"
        else:
            hints = "/history saved sessions  ·  / commands  ·  Ctrl+C exit"
        return [
            ("class:accent", f"   {self.status}"),
            ("class:muted", "  ·  " + self.workspace.root.name),
            ("class:muted", "\n   " + hints),
        ]

    def _placeholder(self):
        if self.history is not None:
            return "Select a saved session"
        if self.panel == "Question":
            return "Ask a question about the saved sources"
        if self.panel:
            return ""
        return "Ask a question or request more research" if self.session else "Ask Indago to research a topic"

    def _choices(self):
        query = self.composer.text.lower()
        if self.history is not None or self.panel or self.dismissed or not query.startswith("/") or any(char.isspace() for char in query):
            return []
        return [name for name in TERMINAL_COMMANDS if name.startswith(query)]

    def _menu(self):
        choices = self._choices()
        return [
            ("class:selected" if index == self.selected % len(choices) else "class:muted",
             f"   {name:12} {TERMINAL_COMMANDS[name]}" + ("\n" if index + 1 < len(choices) else ""))
            for index, name in enumerate(choices)
        ]

    def _input_changed(self, _buffer):
        self.selected = 0
        self.dismissed = False

    def _bindings(self):
        keys = KeyBindings()
        menu = Condition(lambda: bool(self._choices()))

        @keys.add("up", filter=menu, eager=True)
        @keys.add("down", filter=menu, eager=True)
        def select(event):
            self.selected += -1 if event.key_sequence[-1].key == "up" else 1

        @keys.add("escape", filter=menu, eager=True)
        def dismiss(event):
            self.dismissed = True

        @keys.add("escape", filter=~menu, eager=True)
        def back(event):
            if self.searching:
                self.task.cancel()
            elif self.history is not None or self.panel:
                self._back_to_chat()
            elif self.work_started is None:
                self._home()

        browsing = Condition(lambda: self.history is not None)

        @keys.add("up", filter=browsing, eager=True)
        @keys.add("down", filter=browsing, eager=True)
        def history_selection(event):
            if self.history:
                direction = -1 if event.key_sequence[-1].key == "up" else 1
                self.history_index = (self.history_index + direction) % len(self.history)
                self._show_history()

        @keys.add("tab", filter=menu, eager=True)
        def complete(event):
            choices = self._choices()
            self.composer.text = choices[self.selected % len(choices)] + " "
            self.composer.buffer.cursor_position = len(self.composer.text)

        @keys.add("pageup")
        @keys.add("pagedown")
        def scroll(event):
            window = self.transcript.window
            if self.transcript.text and window.render_info:
                direction = -1 if event.key_sequence[-1].key == "pageup" else 1
                window.scroll_by(direction * window.render_info.window_height)

        @keys.add(Keys.ScrollUp, eager=True)
        @keys.add(Keys.ScrollDown, eager=True)
        def ignore_positionless_scroll(event):
            # prompt_toolkit otherwise turns wheel events without coordinates into arrow keys.
            pass

        @keys.add("c-c", eager=True)
        @keys.add("c-d", filter=Condition(lambda: not self.composer.text), eager=True)
        def exit_app(event):
            event.app.exit(result=0)

        @keys.add("enter", eager=True)
        def submit(event):
            if self.history is not None:
                if self.history and (self.task is None or self.task.done()):
                    run = self.history[self.history_index]
                    self.history = None
                    self.chat_view = None
                    self._open_session(run)
                return
            choices = self._choices()
            text = choices[self.selected % len(choices)] if choices else self.composer.text.strip()
            if text.lower() in {"/quit", "/exit", "quit", "exit"}:
                event.app.exit(result=0)
            elif text and (self.task is None or self.task.done()):
                if self.panel == "Question":
                    self.composer.buffer.reset(append_to_history=True)
                    self.task = event.app.create_background_task(self._submit("/question " + question_text(text)))
                elif self.panel:
                    return
                elif text.lower() == "/question" and self.session:
                    self._open_question()
                elif text.lower() == "/search":
                    self.composer.text = "/search "
                    self.composer.buffer.cursor_position = len(self.composer.text)
                else:
                    self.composer.buffer.reset(append_to_history=True)
                    self.task = event.app.create_background_task(self._submit(text))
            elif text:
                self.status = "Working · draft kept"

        return keys

    def _set_transcript(self, text, *, at_end=True):
        self.transcript_styles = {}
        self.transcript.window.scroll_position = None
        self.transcript.buffer.set_document(
            Document(text, len(text) if at_end else 0), bypass_readonly=True,
        )
        self.app.invalidate()

    def _home(self):
        self.history = None
        self.panel = None
        self.chat_view = None
        self.session = None
        self.active_run = None
        self.status = "Research"
        self.composer.buffer.reset()
        self._set_transcript("")

    def _open_panel(self, title, text):
        self.chat_view = (self.transcript.buffer.document, self.transcript.window.scroll_position,
                          self.transcript_styles)
        self.panel = title
        self.composer.buffer.reset()
        self._set_transcript(text, at_end=False)

    def _open_question(self):
        entries = []
        previous = None
        for message in self.session.messages:
            if message.get("role") == "user":
                previous = message
            elif message.get("role") == "assistant":
                if message.get("channel") == "question" or message.get("kind") == "derived_thinking":
                    if previous and (entry := chat_entry(previous)):
                        entries.append(entry)
                    if entry := chat_entry(message):
                        entries.append(entry)
                previous = None
        self.question_start = len(self.session.messages)
        self._open_panel("Question", "\n\n".join(entries) or "Ask about the saved research.")
        if entries:
            self._set_transcript(self.transcript.text)

    def _back_to_chat(self):
        questions = self.panel == "Question"
        self.history = None
        self.panel = None
        self.composer.buffer.reset()
        if self.chat_view is not None:
            document, scroll_position, self.transcript_styles = self.chat_view
            if questions:
                entries = [chat_entry(message) for message in self.session.messages[self.question_start:]]
                additions = "\n\n".join(entry for entry in entries if entry)
                if additions:
                    text = "\n\n".join(part for part in (document.text, additions) if part)
                    document = Document(text, len(text))
            self.transcript.window.scroll_position = scroll_position
            self.transcript.buffer.set_document(document, bypass_readonly=True)
            self.chat_view = None

    def _show_history(self):
        lines = [
            f"{'›' if index == self.history_index else ' '} {session_age(run):>9}  ·  {run.title}"
            for index, run in enumerate(self.history)
        ]
        text = "\n".join(lines)
        cursor = sum(len(line) + 1 for line in lines[:self.history_index])
        self.transcript_styles = {}
        self.transcript.window.scroll_position = None
        self.transcript.buffer.set_document(
            Document(text or "No saved sessions yet.", cursor), bypass_readonly=True,
        )
        self.app.invalidate()

    def _open_session(self, run):
        self.active_run = run
        self.session = self._new_chat(run)
        self.status = "Research session"
        entries = [research_summary(self.workspace, run)]
        if self.session.notice:
            entries.append(self.session.notice)
        entries.extend(entry for message in self.session.messages if (entry := chat_entry(message)))
        self._set_transcript("\n\n".join(entries))

    def _new_chat(self, run):
        session = ResearchChat(self.workspace, run, self.use_paperqa)
        session.conversation.trace = self.trace
        return session

    def _append(self, text, *, category=None):
        buffer = self.transcript.buffer
        follow = buffer.cursor_position == len(buffer.text)
        prefix = buffer.text + ("\n\n" if buffer.text else "")
        text = text.strip()
        if category is not None:
            first_row = prefix.count("\n")
            for row in range(first_row, first_row + text.count("\n") + 1):
                self.transcript_styles[row] = category
        transcript = prefix + text
        cursor = len(transcript) if follow else buffer.cursor_position
        buffer.set_document(Document(transcript, cursor), bypass_readonly=True)
        self.app.invalidate()

    def _working(self):
        elapsed = monotonic() - self.work_started if self.work_started is not None else 0
        dot = "◦" if int(elapsed * 3) % 2 else "•"
        hint = " · Esc to interrupt" if self.searching else ""
        return [("class:muted", f"  {dot} Working ({elapsed_label(elapsed)}{hint})")]

    async def _tick(self):
        while True:
            await asyncio.sleep(0.25)
            self.app.invalidate()

    async def _submit(self, text):
        command = text.lower()
        if command == "/history" or (command == "/session" and not self.session):
            self.chat_view = (self.transcript.buffer.document, self.transcript.window.scroll_position,
                              self.transcript_styles)
            self.history = self.workspace.list_runs()
            self.history_index = 0
            self._show_history()
            return
        if self.session and command in {"/sources", "/source", "/session", "/feature"}:
            target = "/sources" if command == "/source" else command
            title = target[1:].capitalize()
            detail = self.session.respond(target)
            if target == "/session":
                detail += f"\nStarted {session_age(self.active_run)}"
            self._open_panel(title, detail)
            return
        if self.panel == "Question":
            if self.transcript.text == "Ask about the saved research.":
                self._set_transcript("")
            self._set_transcript("\n\n".join(filter(None, (self.transcript.text, "› " + question_text(text)))))
        else:
            self._append("› " + question_text(text))
        ticker = None
        interrupted = False
        try:
            if command == "/help":
                self._append("/history     Browse saved research sessions\n" + command_help())
            elif text.startswith("/") and command.split()[0] not in {"/search", "/question"}:
                self._append("Enter a research topic to start a session.")
            else:
                initial = self.session is None
                request = text.partition(" ")[2].strip() if text.startswith("/search ") else text
                if initial and command.split()[0] == "/question":
                    self._append("Start a research session first.")
                    return
                self.work_started = monotonic()
                self.searching = True
                ticker = self.app.create_background_task(self._tick())
                self.status = "Research session"
                self.app.invalidate()
                if initial:
                    self.active_run = self.workspace.create_run(request)
                    self.session = self._new_chat(self.active_run)
                def progress(update):
                    try:
                        category = getattr(update, "category", None)
                        marker = "-" if category else "•"
                        self._append(f"{marker} {update}", category=category)
                    except Exception:
                        logging.getLogger(__name__).debug("Could not display research progress", exc_info=True)

                if initial and self.collect:
                    await self.collect(self.active_run, progress)
                    answer = research_summary(self.workspace, self.active_run)
                else:
                    answer = await self.session.turn(text, initial=initial, progress=progress)
                self._append("• " + answer)
        except asyncio.CancelledError:
            interrupted = True
            self.status = "Research interrupted"
            self._append("Request interrupted. Any saved sources are available via /sources.")
            raise
        except Exception as exc:
            self.status = "Error"
            self._append(str(exc))
        finally:
            if ticker is not None:
                ticker.cancel()
                elapsed = elapsed_label(monotonic() - self.work_started)
                label = "Interrupted after" if interrupted else "Worked for"
                self._append(f"  {label} {elapsed} · {datetime.now():%H:%M}")
            self.searching = False
            self.work_started = None
            self.app.invalidate()

    def run(self):
        try:
            return self.app.run()
        except (EOFError, KeyboardInterrupt):
            return 0
