from argparse import ArgumentParser
from server_engine.server_factory import build_server
from common.logger import setup_logger


def main() -> None:
    logger = setup_logger("logs/server.log")
    logger.info("Server started")

    parser = ArgumentParser()

    parser.add_argument("--cfg", "-c", type=str, default="cfg/server_config.yaml")
    parser.add_argument("--map", "-m", type=str, default="")
    parser.add_argument("--session", "-s", type=str, default="cfg/session.yaml")
    parser.add_argument("--display", "-d", action="store_true", default=False)
    parser.add_argument(
        "--ui",
        choices=("legacy", "cli", "gui", "tk"),
        default="gui",
    )
    parser.add_argument(
        "--font-size",
        type=int,
        default=24,
        help="GUI font size",
    )
    parser.add_argument(
        "--lights",
        nargs="?",
        const=True,
        default=False,
        metavar="SERVER",
        help="Enable DMX lighting effects, with USB or on a lighting server (HOST or HOST:PORT)",
    )
    args = parser.parse_args()

    cfg = args.cfg
    map_path = args.map
    headless = not args.display
    session = args.session
    font_size = args.font_size
    use_lights = args.lights

    server = build_server(
        ui=args.ui,
        cfg=cfg,
        session=session,
        headless=headless,
        map_path=map_path,
        font_size=font_size,
        use_lights=use_lights,
    )

    server.run_forever()


if __name__ == "__main__":
    main()
