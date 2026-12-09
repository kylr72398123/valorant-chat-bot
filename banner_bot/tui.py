"""Simple Textual TUI for launching Valorant through the local XMPP proxy
and testing API-level All/Team chat + in-place Message-ID edits.

Run:
    py -m banner_bot tui
"""

from __future__ import annotations

import asyncio

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Footer, Header, Input, RichLog, Static

from .xmpp_proxy import ProxyState, RiotXmppProxy, launch_valorant_with_proxy


class BannerTui(App[None]):
    TITLE = "Valorant Banner Bot — XMPP Proxy"
    SUB_TITLE = "API-level All/Team chat + Message-ID edit tester"

    CSS = """
    Screen {
        layout: vertical;
        padding: 1 2;
    }
    #instructions {
        border: round $accent;
        padding: 1 2;
        margin-bottom: 1;
        height: auto;
    }
    #status {
        border: round $primary;
        padding: 1 2;
        margin-bottom: 1;
        height: auto;
    }
    #actions {
        height: auto;
        margin-bottom: 1;
    }
    #actions Button {
        margin-right: 1;
    }
    #msg_input {
        margin-bottom: 1;
    }
    #log {
        border: round $surface-lighten-2;
        height: 1fr;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.proxy = RiotXmppProxy(
            on_log=self._on_proxy_log,
            on_state=self._on_proxy_state,
        )

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(
            "[b]How to use:[/b]\n"
            "  1. Close Valorant if it's currently open.\n"
            "  2. Click [b]Launch Valorant (Proxy)[/b] below — this restarts Riot Client with "
            "[cyan]--client-config-url[/cyan] pointed at our local XMPP proxy.\n"
            "  3. Load into a custom game or match. Once [green]All MUC[/green] / [green]Team MUC[/green] appear, "
            "use the test buttons below (no standing still, supports Message-ID edits).",
            id="instructions",
        )
        yield Static("Starting local proxy…", id="status")
        yield Input(
            value="hello from xmpp proxy",
            placeholder="Message text to send…",
            id="msg_input",
        )
        with Horizontal(id="actions"):
            yield Button("Launch Valorant (Proxy)", id="btn_launch", variant="success")
            yield Button("Send All", id="btn_all", variant="primary")
            yield Button("Send Team", id="btn_team", variant="primary")
            yield Button("Test Edit (Same ID)", id="btn_edit", variant="warning")
            yield Button("Quit", id="btn_quit", variant="error")
        yield RichLog(id="log", highlight=True, markup=True)
        yield Footer()

    async def on_mount(self) -> None:
        await self.proxy.start()
        self._render_status(self.proxy.state)

    async def on_unmount(self) -> None:
        await self.proxy.stop()

    def _on_proxy_log(self, msg: str) -> None:
        try:
            log = self.query_one("#log", RichLog)
            log.write(msg)
        except Exception:
            pass

    def _on_proxy_state(self, st: ProxyState) -> None:
        try:
            self._render_status(st)
        except Exception:
            pass

    def _render_status(self, st: ProxyState) -> None:
        xmpp = "[green]CONNECTED[/green]" if st.xmpp_connected else "[yellow]WAITING[/yellow]"
        all_m = f"[green]{st.all_muc}[/green]" if st.all_muc else "[dim]not joined yet[/dim]"
        team_m = f"[green]{st.team_muc}[/green]" if st.team_muc else "[dim]not joined yet[/dim]"
        self.query_one("#status", Static).update(
            f"[b]Config Proxy:[/b] http://127.0.0.1:{st.config_port}   "
            f"[b]XMPP Tunnel:[/b] {xmpp}\n"
            f"[b]All MUC:[/b]  {all_m}\n"
            f"[b]Team MUC:[/b] {team_m}"
        )

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn_quit":
            self.exit()
            return

        if bid == "btn_launch":
            try:
                launch_valorant_with_proxy(self.proxy.state.config_port)
                self._on_proxy_log(
                    f"[green]Launched Riot Client + Valorant with "
                    f"--client-config-url=http://127.0.0.1:{self.proxy.state.config_port}[/green]"
                )
            except Exception as exc:
                self._on_proxy_log(f"[red]Launch failed: {exc}[/red]")
            return

        text = self.query_one("#msg_input", Input).value.strip() or "hello from proxy"

        if bid == "btn_all":
            try:
                await self.proxy.send_groupchat(self.proxy.state.all_muc, text)
            except Exception as exc:
                self._on_proxy_log(f"[red]Send All error: {exc}[/red]")
            return

        if bid == "btn_team":
            try:
                await self.proxy.send_groupchat(self.proxy.state.team_muc, text)
            except Exception as exc:
                self._on_proxy_log(f"[red]Send Team error: {exc}[/red]")
            return

        if bid == "btn_edit":
            muc = self.proxy.state.all_muc or self.proxy.state.team_muc
            if not muc:
                self._on_proxy_log("[red]No All/Team MUC detected yet — load into a match first.[/red]")
                return
            try:
                mid = await self.proxy.send_groupchat(muc, f"[1/2] {text}")
                await asyncio.sleep(1.5)
                await self.proxy.send_groupchat(muc, f"[2/2 EDITED] {text}", msg_id=mid)
                self._on_proxy_log(f"[green]Sent 2 frames with same id={mid}[/green]")
            except Exception as exc:
                self._on_proxy_log(f"[red]Edit test error: {exc}[/red]")


def run_tui() -> None:
    BannerTui().run()
