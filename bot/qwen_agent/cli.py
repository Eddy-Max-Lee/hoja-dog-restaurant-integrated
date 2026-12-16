import argparse
import asyncio
import os
import uuid

from qwen_agent.app.core.config import get_settings
from qwen_agent.app.models.schemas import ChatMessage
from qwen_agent.app.providers.base import Provider
from qwen_agent.app.services.chat_service import build_provider


async def run_one_shot_agent_chat(
    *,
    provider: Provider,
    app_id: str,
    user_text: str,
    session_id: str,
    user_id: str | None,
    history: list[ChatMessage] | None = None,
) -> str:
    history = list(history or [])
    history.append(ChatMessage(role="user", content=user_text))
    response = await provider.chat_agent(
        app_id=app_id,
        prompt=user_text,
        session_id=session_id,
        user_id=user_id,
        debug=False,
        history=history,
    )
    return response.reply_text


async def run_interactive_agent_cli(
    *,
    provider: Provider,
    app_id: str,
    user_id: str | None,
    session_id: str,
) -> int:
    print(f"Qwen Agent CLI started. app_id={app_id} session_id={session_id}")
    print("Type /exit to quit.")
    history: list[ChatMessage] = []

    while True:
        try:
            user_text = input("you> ").strip()
        except EOFError:
            print()
            return 0

        if not user_text:
            continue
        if user_text in {"/exit", "/quit"}:
            return 0

        reply = await run_one_shot_agent_chat(
            provider=provider,
            app_id=app_id,
            user_text=user_text,
            session_id=session_id,
            user_id=user_id,
            history=history,
        )
        history.append(ChatMessage(role="user", content=user_text))
        history.append(ChatMessage(role="assistant", content=reply))
        print(f"agent> {reply}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Chat with a Qwen/Bailian agent from the terminal.")
    parser.add_argument("--agent-app-id", required=True, help="Bailian agent app_id")
    parser.add_argument("--message", help="Send one message and exit")
    parser.add_argument("--user-id", help="Optional external user id")
    parser.add_argument("--session-id", help="Optional session id")
    parser.add_argument(
        "--provider-mode",
        choices=["mock", "real"],
        help="Override provider mode. Default comes from QWEN_AGENT_PROVIDER_MODE.",
    )
    return parser


async def _main_async(args: argparse.Namespace) -> int:
    if args.provider_mode:
        os.environ["QWEN_AGENT_PROVIDER_MODE"] = args.provider_mode

    settings = get_settings()
    provider = build_provider(settings)
    session_id = args.session_id or f"cli_{uuid.uuid4().hex[:12]}"

    if args.message:
        reply = await run_one_shot_agent_chat(
            provider=provider,
            app_id=args.agent_app_id,
            user_text=args.message,
            session_id=session_id,
            user_id=args.user_id,
        )
        print(reply)
        return 0

    return await run_interactive_agent_cli(
        provider=provider,
        app_id=args.agent_app_id,
        user_id=args.user_id,
        session_id=session_id,
    )


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
