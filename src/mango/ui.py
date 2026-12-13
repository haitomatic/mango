"""A keyboard-first terminal workspace for Mango."""

import asyncio
import os
from collections import Counter
from time import monotonic

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, RichLog, Static

from . import providers, runner, workflow
from .cli import open_preview

GOLD, MINT, MUTED, PAPER, RED = "#ffb446", "#8adbb5", "#99a69f", "#f1f2e9", "#ff8f7e"


def logo():
    rows = [
        ("      ▄██▀", "                               "),
        ("  ▄████▄  ", "█▀▄▀█  ▄▀▀█  █▀▀▄  ▄▀▀█  ▄▀▀▄"),
        (" ████▓▓█  ", "█ █ █  █  █  █  █  █  █  █  █"),
        (" ▀██▓▓▀   ", "▀ ▀ ▀  ▀▀▀▀  ▀  ▀  ▀▀▀█  ▀▀▀▀"),
        ("          ", "                   ▀▀▀         "),
    ]
    wordmark = Text()
    for i, (fruit, letters) in enumerate(rows):
        wordmark.append(fruit, MINT if not i else GOLD)
        wordmark.append("  " + letters + ("\n" if i < 4 else ""), "bold " + PAPER)
    return wordmark


class Approval(ModalScreen[bool]):
    BINDINGS = (("escape", "cancel", "Cancel"),)

    def __init__(self, result):
        super().__init__()
        self.result = result

    def compose(self):
        with Vertical(id="dialog"):
            yield Static("Approve this design?", classes="title")
            yield Static(self.result.name + "  ·  " + self.result.candidate, markup=False)
            yield Static(
                "Save a versioned ZIP. Physical tests remain open. No hardware will be operated.",
                id="scope",
            )
            with Horizontal(classes="actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Approve design", id="confirm", classes="primary")

    def action_cancel(self):
        self.dismiss(False)

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "confirm")


class Studio(App):
    TITLE = "Mango"
    ENABLE_COMMAND_PALETTE = False
    CSS_PATH = "studio.tcss"
    BINDINGS = (
        ("ctrl+q", "quit", "Quit"),
        Binding("ctrl+n", "home", "New", priority=True),
        Binding("ctrl+d", "demo", "Demo", priority=True),
        Binding("ctrl+p", "provider", "Provider", priority=True),
        ("escape", "back", "Back"),
    )

    def __init__(self, project=None, action="home", provider=None, model=None, destination=None):
        super().__init__()
        self.project, self.start_action = project, action
        self.options = providers.installed()
        self.provider = provider or os.getenv("MANGO_PROVIDER") or next(iter(self.options), None)
        self.override = provider
        self.model, self.destination = model, destination
        self.job = self.result = None
        self.page = "home"
        self.paths = []
        self.started = 0.0

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static("  ◒   MANGO", id="brand")
            yield Static(" /  Workspace", id="crumb")
            yield Button("", id="provider", compact=True)
        with Vertical(id="frame"):
            with Vertical(id="home"):
                yield Static(logo(), id="logo")
                yield Static("What should your robot do?", id="question")
                with Horizontal(id="composer"):
                    yield Input(placeholder="A mini rover that draws a square…", id="prompt")
                    yield Button("Design  ↵", id="send", classes="primary")
                yield Button("▷  Try Doodle  ·  offline demo", id="demo", compact=True)
                yield Static("RECENT PROJECTS", classes="caption", id="recent-title")
                yield OptionList(id="recent", markup=False)
            with Vertical(id="working"):
                yield Static("Building", id="activity", classes="title", markup=False)
                yield Static("", id="elapsed")
                yield RichLog(id="log", max_lines=200, min_width=20, wrap=True, markup=False)
                yield Button("Stop  esc", id="stop")
            with Vertical(id="details"):
                yield Static("", id="name", markup=False, classes="title")
                yield Static("", id="summary", markup=False)
                with VerticalScroll(id="scroll"):
                    yield Static("", id="report", markup=False)
                yield Input(id="change", placeholder="Describe a change and press Enter")
                with Horizontal(classes="actions"):
                    yield Button("3D view", id="view")
                    yield Button("Guide", id="guide")
                    yield Button("Revise", id="revise")
                    yield Button("Resume", id="resume")
                    yield Button("Discard", id="discard")
                    yield Button("Approve", id="approve", classes="primary")
                    yield Button("Home", id="new")
        yield Static("", id="keys")

    def on_resize(self, event):
        self.screen.set_class(event.size.width < 68, "narrow")
        self.screen.set_class(event.size.height < 25, "short")
        self.screen.set_class(event.size.height < 20 or event.size.width < 46, "tiny")

    def on_mount(self):
        self.set_interval(0.5, self.timer_tick)
        self.provider_label()
        if self.start_action == "home":
            self.action_home()
        elif self.start_action == "review":
            self.inspect_project()
        else:
            self.start("build" if self.start_action == "build" else "resume")

    def provider_label(self):
        label = providers.PROVIDERS.get(self.provider, "Offline")
        self.query_one("#provider", Button).label = f"⇄  {label}  ^P"

    def action_provider(self):
        if self.job:
            return
        if len(self.options) <= 1:
            self.notify("Run mango providers to check installed CLIs.")
            return
        index = self.options.index(self.provider) if self.provider in self.options else -1
        self.provider = self.override = self.options[(index + 1) % len(self.options)]
        self.model = None
        self.provider_label()

    def show_page(self, page):
        self.page = page
        for section in ("home", "working", "details"):
            self.query_one("#" + section).display = section == page
        label, keys = {
            "home": ("Workspace", "^D Demo    ^P Provider    Tab Navigate    ^Q Quit"),
            "working": ("Build", "Esc  Stop and keep project     ^Q  Quit"),
            "details": ("Project", "Esc Back    Tab Navigate    ^N New    ^Q Quit"),
        }[page]
        self.query_one("#crumb", Static).update(" /  " + label)
        self.query_one("#keys", Static).update(keys)
        self.query_one("#provider").disabled = page == "working"

    def action_home(self):
        if self.job:
            return
        self.show_page("home")
        self.paths = workflow.projects()[:15]
        folder_list = self.query_one("#recent", OptionList)
        folder_list.clear_options()
        for path in self.paths:
            row = Text("  ◇  ", style=MUTED)
            row.append(path.name, PAPER)
            row.append("     ↗", GOLD)
            folder_list.add_option(row)
        for key in ("#recent-title", "#recent"):
            self.query_one(key).display = bool(self.paths)
        self.query_one("#prompt").focus()

    def on_option_list_option_selected(self, event):
        self.project = self.paths[event.option_index]
        self.inspect_project()

    def action_demo(self):
        if self.page == "home":
            try:
                self.project = workflow.demo(self.destination)
                self.destination = None
                self.start()
            except OSError as exc:
                self.notify(str(exc), severity="error")

    def action_back(self):
        if self.job:
            self.job.cancel()
        elif self.page == "details" and self.query_one("#change").display:
            self.query_one("#change").display = False
            self.query_one("#revise").focus()
        elif self.page == "details":
            self.action_home()
        else:
            self.query_one("#prompt").focus()

    def submit(self, field):
        prompt = field.value.strip()
        if self.job or not prompt:
            field.focus()
            return
        try:
            self.project = workflow.begin(
                prompt,
                self.provider,
                self.model,
                self.destination,
                revise=self.project if field.id == "change" else None,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            self.notify(str(exc), severity="error")
            return
        self.destination = None
        field.value = ""
        self.start()

    def on_input_submitted(self, event):
        self.submit(event.input)

    def start(self, action="resume"):
        if self.job:
            return
        self.show_page("working")
        self.query_one("#log", RichLog).clear()
        self.query_one("#activity", Static).update(self.project.name)
        self.started = monotonic()
        self.timer_tick()
        self.query_one("#stop").focus()
        self.job = self.run_worker(self.perform(action), exit_on_error=False)

    def timer_tick(self):
        if self.page == "working":
            seconds = int(monotonic() - self.started)
            dot = "◐◓◑◒"[int(monotonic() * 2) % 4]
            self.query_one("#elapsed", Static).update(
                f"{dot}  Working    {seconds // 60:02}:{seconds % 60:02}"
            )

    def progress(self, line):
        color = MINT if line.startswith("pass") else RED if line.startswith("fail") else PAPER
        self.query_one("#log", RichLog).write(Text(line, color))

    async def perform(self, action):
        message = ""
        try:
            if action == "resume":
                await workflow.resume(self.project, self.progress, self.override, self.model)
            elif action == "approve":
                await workflow.approve(self.project, self.result.candidate, self.progress)
            else:
                await workflow.build(self.project, self.progress)
        except asyncio.CancelledError:
            message = "Stopped. Your project is saved."
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            message = str(exc)
        finally:
            self.job = None
        self.inspect_project(message)

    def inspect_project(self, message=""):
        self.show_page("details")
        self.result = result = runner.snapshot(self.project)
        try:
            state = workflow.session(self.project)
        except (OSError, TypeError, ValueError) as exc:
            message, state = str(exc), {}
        pending = state.get("phase") in runner.PENDING
        if pending and not self.override and state.get("provider") in providers.PROVIDERS:
            self.provider = state["provider"]
            self.provider_label()
        status = "unfinished" if pending else result.status
        self.query_one("#name", Static).update(Text(result.name, "bold"))
        counts = Counter(c.get("status") for c in result.checks)
        summary = Text(status.upper(), style=GOLD)
        if result.candidate:
            summary.append("  " + result.candidate, PAPER)
        if counts:
            summary.append(f"    {counts['pass']} passed", MINT)
            if counts["fail"]:
                summary.append(f"   {counts['fail']} failed", RED)
            summary.append(f"   {counts['manual']} manual", MUTED)
        self.query_one("#summary", Static).update(summary)
        report = Text()
        problem = message or result.error or state.get("issue")
        if problem:
            report.append(str(problem) + "\n\n", RED)
        if result.pending:
            report.append(f"Unfinished request  {result.pending}\n", GOLD)
            report.append("Any candidate below predates it. Resume or discard it.\n\n", MUTED)
        if result.archive:
            report.append(f"Archived  {result.archive}\n\n", MINT)
        report.append(f"{os.path.relpath(result.run or self.project)}\n\n", MUTED)
        for item in sorted(result.checks, key=lambda c: c.get("status") == "pass"):
            mark, color = {"fail": ("×", RED), "pass": ("✓", MINT)}.get(item.get("status"), ("◇", GOLD))
            report.append(f"{mark}  {item.get('id')}   ", color)
            report.append(str(item.get("detail")) + "\n\n", PAPER)
        self.report = report
        self.query_one("#report", Static).update(report)
        self.query_one("#scroll").scroll_home(animate=False)
        self.query_one("#guide", Button).label = "Guide"
        self.query_one("#change").display = False
        self.query_one("#change", Input).value = ""
        self.query_one("#view").display = bool(result.run and (result.run / "preview.html").is_file())
        self.query_one("#guide").display = (self.project / "guide.md").is_file()
        self.query_one("#revise").display = (self.project / "plan.json").is_file()
        self.query_one("#approve").display = status == "review"
        self.query_one("#resume").display = pending
        self.query_one("#discard").display = pending and state.get("phase") != "publish"
        self.query_one("#resume" if pending else "#scroll").focus()

    def toggle_guide(self):
        button = self.query_one("#guide", Button)
        guide = str(button.label) == "Guide"
        if guide:
            contents = (self.project / "guide.md").read_text(encoding="utf-8")
            self.query_one("#report", Static).update(Text(contents))
        else:
            self.query_one("#report", Static).update(self.report)
        button.label = "Checks" if guide else "Guide"
        self.query_one("#scroll").scroll_home(animate=False)
        self.query_one("#scroll").focus()

    def on_button_pressed(self, event):
        key = event.button.id
        actions = {
            "provider": self.action_provider,
            "demo": self.action_demo,
            "stop": self.action_back,
            "new": self.action_home,
            "guide": self.toggle_guide,
            "view": lambda: open_preview(self.result),
            "resume": self.start,
            "send": lambda: self.submit(self.query_one("#prompt", Input)),
        }
        try:
            if key in actions:
                actions[key]()
            elif key == "revise":
                field = self.query_one("#change", Input)
                field.display = True
                field.focus()
            elif key == "discard":
                self.notify(f"Dropped  {workflow.discard(self.project)}")
                self.inspect_project()
            elif key == "approve":
                self.push_screen(Approval(self.result), lambda ok: self.start("approve") if ok else None)
        except (ValueError, OSError, RuntimeError) as exc:
            self.notify(str(exc), severity="error")
