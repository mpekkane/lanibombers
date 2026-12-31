from __future__ import annotations

from server_engine.server_base import BomberServerBase

import curses
import textwrap
from pathlib import Path
from typing import Any, Optional

from common.logger import read_log_tail
from game_engine.session_parser import SessionPlayer
from game_engine.state_machine import ServerState
from network_stack.shared.web_utils import get_local_ip


class CursesBomberServer(BomberServerBase):
    """
    ncurses UI.

    This class only handles presentation and admin input.
    Game/shop/lobby logic stays in BomberServerBase.

    Controls:
        STOPPED:
            S / Y / Enter : start server
            Q             : quit app

        LOBBY:
            S / Y / Enter : start game, if players exist
            Q             : stop server
            A             : toggle Red Alert

        SHOP/GAME/END:
            Q             : stop server

        While connected:
            Up / Down     : select player or spectator
            K             : kick selected player or spectator
    """

    def __init__(
        self,
        cfg: str,
        session_setup: str,
        headless: bool,
        map_path: Optional[str],
        log_path: str = "logs/server.log",
        use_lights: bool = False,
    ) -> None:
        self.log_path = Path(log_path)
        self._server_ip = "-"
        self._player_rows: list[SessionPlayer] = []
        self._selected_player: SessionPlayer | None = None
        self._status_message = ""

        self.stdscr: Optional[Any] = None
        self._quit_requested = False
        self._start_requested = False
        self._stop_server_requested = False

        # No curses printout buffer. UI-visible text comes from the actual log file.
        # If BomberServerBase still expects a text callback, swallow it here.
        super().__init__(
            cfg,
            session_setup,
            headless,
            map_path,
            log=lambda _text: None,
            use_lights=use_lights,
        )

        self.debug_prints = False

    ##################
    # UI lifecycle hooks
    ##################

    def ui_start(self) -> None:
        self._server_ip = get_local_ip()
        self.stdscr = curses.initscr()
        curses.noecho()
        curses.cbreak()
        curses.curs_set(0)

        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()

            curses.init_pair(1, curses.COLOR_CYAN, -1)  # titles
            curses.init_pair(2, curses.COLOR_YELLOW, -1)  # commands
            curses.init_pair(3, curses.COLOR_GREEN, -1)  # status/good
            curses.init_pair(4, curses.COLOR_RED, -1)  # stop/quit/danger

        assert self.stdscr is not None
        self.stdscr.keypad(True)
        self.stdscr.nodelay(True)
        self.stdscr.timeout(100)

    def ui_stop(self) -> None:
        if self.stdscr is None:
            return

        try:
            self.stdscr.keypad(False)
            curses.nocbreak()
            curses.echo()
            curses.endwin()
        finally:
            self.stdscr = None

    def ui_tick(self) -> None:
        self._handle_keys()
        self._draw_screen()

    def ui_should_quit(self) -> bool:
        return self._quit_requested

    def ui_start_requested(self) -> bool:
        if not self._start_requested:
            return False

        self._start_requested = False
        return True

    def ui_stop_server_requested(self) -> bool:
        if not self._stop_server_requested:
            return False

        self._stop_server_requested = False
        return True

    def ui_show_scores(self) -> None:
        return

    def ui_show_end_message(self) -> None:
        return

    ##################
    # input
    ##################

    def _handle_keys(self) -> None:
        if self.stdscr is None:
            return

        while True:
            key = self.stdscr.getch()

            if key == -1:
                break

            state = self.state_machine.get_state()

            if key in (ord("q"), ord("Q")):
                self._status_message = ""
                if state.name == "STOPPED":
                    self._quit_requested = True
                else:
                    self._stop_server_requested = True
                return

            if key in (ord("s"), ord("S"), ord("y"), ord("Y"), 10, 13):
                if state.name in ("STOPPED", "LOBBY"):
                    self._status_message = ""
                    self._start_requested = True
            elif key in (ord("a"), ord("A")) and state == ServerState.LOBBY:
                self.toggle_lobby_alert()
            elif key in (curses.KEY_UP, curses.KEY_DOWN) and self._player_rows:
                rows = self._player_rows
                selected = self._selected_player
                index = 0
                if selected is not None and selected in rows:
                    offset = -1 if key == curses.KEY_UP else 1
                    index = rows.index(selected) + offset
                self._selected_player = rows[max(0, min(index, len(rows) - 1))]
                self._status_message = ""
            elif key in (ord("k"), ord("K")):
                self._kick_selected_player()

    def _kick_selected_player(self) -> None:
        player = self._selected_player
        if player is None:
            self._status_message = "Use Up/Down to select a player."
        elif self.kick_player(player):
            self._status_message = f"Kick requested for {player.name}"
            self._selected_player = None
        else:
            self._status_message = f"{player.name} is no longer connected."
            self._selected_player = None

    ##################
    # drawing helpers
    ##################

    def _safe_addstr(self, stdscr: Any, y: int, x: int, text: str) -> None:
        try:
            height, width = stdscr.getmaxyx()

            if y < 0 or y >= height:
                return

            if x < 0 or x >= width:
                return

            stdscr.addstr(y, x, text[: max(0, width - x - 1)])

        except curses.error:
            pass

    def _safe_addstr_attr(
        self,
        stdscr: Any,
        y: int,
        x: int,
        text: str,
        attr: int,
    ) -> None:
        try:
            height, width = stdscr.getmaxyx()

            if y < 0 or y >= height:
                return

            if x < 0 or x >= width:
                return

            stdscr.addstr(y, x, text[: max(0, width - x - 1)], attr)

        except curses.error:
            pass

    def _color(self, pair: int) -> int:
        if curses.has_colors():
            return curses.color_pair(pair)
        return curses.A_NORMAL

    ##################
    # drawing
    ##################

    def _draw_screen(self) -> None:
        if self.stdscr is None:
            return

        stdscr = self.stdscr
        stdscr.erase()

        state = self.state_machine.get_state()
        height, width = stdscr.getmaxyx()
        if height < 16 or width < 40:
            self._player_rows = []
            self._selected_player = None
            self._safe_addstr(stdscr, 0, 0, "Terminal too small")
            stdscr.refresh()
            return

        players, spectators = self.get_player_roster()
        self._player_rows = players + spectators
        if self._selected_player not in self._player_rows:
            self._selected_player = None

        status_y = 3
        players_y = 9
        footer_height = 4
        footer_y = height - footer_height

        log_y = min(players_y + 18, max(players_y + 4, height // 2))
        if log_y + 3 > footer_y:
            log_y = footer_y

        title_attr = self._color(1) | curses.A_BOLD
        self._safe_addstr_attr(
            stdscr,
            0,
            0,
            "LANIBOMBERS SERVER",
            title_attr,
        )
        self._safe_addstr(stdscr, 1, 0, "=" * min(60, max(0, width - 1)))

        state_attr = self._color(3) | curses.A_BOLD
        self._safe_addstr(stdscr, status_y, 0, "State          : ")
        state_text = state.name
        if state == ServerState.LOBBY:
            state_text += f" | Red Alert {'on' if self.lobby_alert else 'off'}"
        self._safe_addstr_attr(stdscr, status_y, 17, state_text, state_attr)

        self._safe_addstr(
            stdscr, status_y + 1, 0,
            f"Connected      : {len(self._player_rows)} ({len(spectators)} spectating)",
        )
        self._safe_addstr(
            stdscr, status_y + 2, 0, f"Rounds left    : {self.rounds_left}"
        )
        self._safe_addstr(
            stdscr, status_y + 3, 0, f"Server IP      : {self._server_ip}"
        )
        avg_ping = f"{self.average_ping / 1e6:.2f} ms" if self.average_ping >= 0 else "-"
        self._safe_addstr(
            stdscr, status_y + 4, 0, f"Ping / Pong    : {self.ping_count}/{self.pong_count} ({avg_ping})"
        )
        fraction = self.session.death_penalty
        penalty = "off" if fraction is None else f"keep {fraction:.4g} on death"
        self._safe_addstr(stdscr, status_y + 5, 0, f"Death penalty  : {penalty}")

        self._draw_players(
            stdscr=stdscr,
            y=players_y,
            max_y=log_y - 1,
            width=width - 1,
            active_count=len(players),
        )

        if log_y < footer_y:
            self._draw_log_file(
                stdscr=stdscr,
                y=log_y,
                x=0,
                height=footer_y - log_y,
                width=width - 1,
            )

        self._draw_footer(stdscr, height, width)

        stdscr.refresh()

    def _draw_players(
        self,
        stdscr: Any,
        y: int,
        max_y: int,
        width: int,
        active_count: int,
    ) -> None:
        title_attr = self._color(1) | curses.A_BOLD

        self._safe_addstr_attr(stdscr, y, 0, "Players / Scoreboard", title_attr)
        self._safe_addstr(stdscr, y + 1, 0, "-" * min(60, max(0, width - 1)))

        first_row = y + 2

        if first_row > max_y:
            return

        rows = self._player_rows
        if not rows:
            self._safe_addstr(stdscr, first_row, 0, "No players connected")
            return

        visible_count = max_y - first_row + 1
        first_index = 0
        if self._selected_player is not None:
            selected_index = rows.index(self._selected_player)
            first_index = max(0, selected_index - visible_count + 1)

        for index, player in enumerate(rows[first_index:first_index + visible_count], first_index):
            if index < active_count:
                line = f"{index + 1:>2}. {player.name:<18} score={player.score:<4} money={player.money:<4}"
            else:
                line = f"    {player.name:<18} spectating"
            attr = curses.A_REVERSE if player is self._selected_player else curses.A_NORMAL
            self._safe_addstr_attr(stdscr, first_row + index - first_index, 0, line, attr)

    def _wrap_lines(self, lines: list[str], width: int) -> list[str]:
        if width <= 1:
            return lines

        wrapped: list[str] = []

        for line in lines:
            if not line:
                wrapped.append("")
                continue

            parts = textwrap.wrap(
                line,
                width=max(1, width - 1),
                replace_whitespace=False,
                drop_whitespace=False,
                break_long_words=True,
                break_on_hyphens=False,
            )

            if not parts:
                wrapped.append("")
            else:
                wrapped.extend(parts)

        return wrapped

    def _draw_panel(
        self,
        stdscr: Any,
        y: int,
        x: int,
        height: int,
        width: int,
        title: str,
        lines: list[str],
        wrap: bool = False,
    ) -> None:
        if height <= 0 or width <= 0:
            return

        title_attr = self._color(1) | curses.A_BOLD

        self._safe_addstr_attr(stdscr, y, x, title, title_attr)
        self._safe_addstr(stdscr, y + 1, x, "-" * max(0, width - 1))

        body_height = max(0, height - 2)

        if wrap:
            lines = self._wrap_lines(lines, width)

        visible_lines = lines[-body_height:]

        for i, line in enumerate(visible_lines):
            self._safe_addstr(stdscr, y + 2 + i, x, line[: width - 1])

    def _draw_log_file(
        self,
        stdscr: Any,
        y: int,
        x: int,
        height: int,
        width: int,
    ) -> None:
        max_lines = max(20, height * 2)
        lines = read_log_tail(self.log_path, max_lines)

        self._draw_panel(
            stdscr=stdscr,
            y=y,
            x=x,
            height=height,
            width=width,
            title=f"Log file: {self.log_path}",
            lines=lines,
            wrap=True,
        )

    def _draw_footer(self, stdscr: Any, height: int, width: int) -> None:
        footer_y = height - 4
        self._safe_addstr(stdscr, footer_y, 0, "-" * min(60, width - 1))

        state = self.state
        if state == ServerState.STOPPED:
            controls = "S/Enter: start server   Q: quit"
        elif state == ServerState.LOBBY:
            if self.players:
                controls = "S/Enter: start game   Q: stop server"
            else:
                controls = "Waiting for players   Q: stop server"
        else:
            controls = "Q: stop server"

        cmd_attr = self._color(2) | curses.A_BOLD
        self._safe_addstr_attr(stdscr, footer_y + 1, 0, controls, cmd_attr)

        actions = "A: Red Alert   " if state == ServerState.LOBBY else ""
        if self._player_rows:
            actions += "Up/Down: select   K: kick"
        self._safe_addstr(stdscr, footer_y + 2, 0, actions)
        self._safe_addstr(stdscr, footer_y + 3, 0, self._status_message)
