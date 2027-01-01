from __future__ import annotations

import queue
import random
import socket
import threading
import time


class RemoteLightingEffects:
    """
    Used instead of LightingEffects when the lights are on a flatout-dmx lighting
    server. Only names the effects; the server knows the lights and what they do.
    """

    PORT = 7777
    TIMEOUT = 1.0
    RETRY_INTERVAL = 5.0
    # A late flash is worse than none.
    MAX_FX_AGE = 0.5

    def __init__(self, address: str) -> None:
        host, _, port = address.partition(":")
        self.address = (host, int(port or self.PORT))
        self.socket = None
        self.retry_at = 0.0
        self.state = "dark"
        self.messages: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        # The server gives the lights back when the connection closes.
        self.messages.put(None)
        self.thread.join()

    # States

    def server_alert(self) -> None:
        self._set_state("alert")

    def server(self) -> None:
        self._set_state("lobby")

    def shop(self) -> None:
        self._set_state("shop")

    def game(self) -> None:
        self._set_state("game")

    def win(self, r: int, g: int, b: int) -> None:
        self._set_state(f"win {r} {g} {b}")

    def nuke_warning(self, active: bool = True) -> None:
        if active and self.state != "nuke_warning":
            self._set_state("nuke_warning")
        elif not active and self.state == "nuke_warning":
            self._set_state("game")

    def stop_fx(self) -> None:
        self._set_state("dark")

    # Events

    def countdown(self) -> None:
        self.state = "dark"
        self._fx("countdown")

    def small_bomb(self) -> None:
        self._fx("small_bomb")

    def medium_bomb(self) -> None:
        self._fx("medium_bomb")

    def big_bomb(self) -> None:
        self._fx("big_bomb")

    def strobe_bomb(self) -> None:
        self._fx("strobe_bomb")

    def nuke(self) -> None:
        self._fx("nuke")

    def random_bomb(self) -> None:
        self._fx(random.choice(("small_bomb", "medium_bomb", "big_bomb", "strobe_bomb")))

    # Logic

    def _set_state(self, state: str) -> None:
        self.state = state
        self.messages.put((state, None))

    def _fx(self, name: str) -> None:
        self.messages.put((name, time.monotonic()))

    def _run(self) -> None:
        while True:
            try:
                message = self.messages.get(timeout=self.RETRY_INTERVAL)
            except queue.Empty:
                # Notices a lost server, and brings the state back after one.
                message = ("", None)
            if message is None:
                break
            name, queued_at = message
            if queued_at is not None and time.monotonic() - queued_at > self.MAX_FX_AGE:
                continue
            self._send(f"lani {name}" if name else "ping")
        self._disconnect()

    def _send(self, line: str) -> None:
        # The game goes on without lights if the server is lost.
        try:
            if self.socket is None:
                if time.monotonic() < self.retry_at:
                    return
                self.socket = socket.create_connection(self.address, self.TIMEOUT)
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.answers = self.socket.makefile("r", encoding="utf-8")
                print(f"Connected to the lighting server at {self.address[0]}")
                if line == "ping":
                    line = f"lani {self.state}"
            self.socket.sendall(f"{line}\n".encode())
            answer = self.answers.readline().strip()
            if not answer:
                raise ConnectionError("connection closed")
            if answer.startswith("error"):
                print(f"Lighting server: {answer}")
        except OSError as e:
            print(f"No lighting server at {self.address[0]}: {e}")
            self._disconnect()
            self.retry_at = time.monotonic() + self.RETRY_INTERVAL

    def _disconnect(self) -> None:
        if self.socket is not None:
            self.answers.close()
            self.socket.close()
            self.socket = None
