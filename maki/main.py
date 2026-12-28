import typer
import asyncio

from config import MakiConfig, fetch_maki_config, fetch_bot_token
from deps import MakiDeps
from memory import Memory
from router import MakiRouter
from tools.communication import Communication, set_important_guard
from wakeword.wakeword import Wakeword
from triggers import AutonomousTrigger, ChatKeywordTrigger, VadTrigger
from pydantic_ai.native_tools import WebFetchTool, WebSearchTool
from rich.console import Console

from tools.twitch import TwitchChatClient, TwitchTool
from tools.random_tool import random_tools
from tools.screenshot import ScreenshotTool
from tools.summary import StreamSummary
from tools.active_events import ActiveEvents
from logger import install_console_hijack, broadcast_logs
from shared.bus_receiver import run_receiver

app = typer.Typer()
console = Console()


def _autonomous_timing(cfg: MakiConfig) -> tuple[int, ...]:
    return (
        cfg.autonomous_mean_s,
        cfg.autonomous_sd_s,
        cfg.autonomous_min_s,
        cfg.autonomous_max_s,
    )


async def _main():
    print("[CORE] Maki starting up")
    config = await fetch_maki_config()
    bot_token = await fetch_bot_token()

    print("[CORE] Initializing tools")
    twitch = TwitchTool(config, bot_token)
    twitch_chat = TwitchChatClient(
        config.broadcaster_name, ignored_users=config.ignored_users
    )
    communication = Communication(config)
    screenshot = ScreenshotTool(config, communication)
    summary = StreamSummary()
    active_events = ActiveEvents()

    memory = Memory(config.openrouter_api_key)

    install_console_hijack()
    _log_broadcast_task = asyncio.create_task(broadcast_logs(communication._ws_send))
    print("[CORE] Console hijack installed, log broadcast task created")

    _IMPORTANT_ACTIVE = False
    current_task: asyncio.Task | None = None

    deps = MakiDeps(
        config=config,
        twitch=twitch,
        twitch_chat=twitch_chat,
        communication=communication,
        screenshot=screenshot,
        memory=memory,
    )

    autonomous = AutonomousTrigger(lambda: deps.config)
    chat_keyword = ChatKeywordTrigger()

    def _sync_autonomous_pause() -> None:
        autonomous.set_paused(
            _IMPORTANT_ACTIVE or (current_task is not None and not current_task.done())
        )

    _sync_autonomous_pause()

    async def _on_control_important(msg: dict) -> None:
        nonlocal _IMPORTANT_ACTIVE
        if msg.get("op") != "important":
            return
        _IMPORTANT_ACTIVE = bool(msg.get("importantActive"))
        set_important_guard(_IMPORTANT_ACTIVE)
        print(f"[CORE] Important mode {'enabled' if _IMPORTANT_ACTIVE else 'disabled'}")
        _sync_autonomous_pause()

    async def _on_token_refreshed(msg: dict) -> None:
        print("[CORE] Received tokenRefreshed bus message, re-fetching bot token")
        try:
            new_token = await fetch_bot_token()
            await twitch.apply_refreshed_token(new_token)
            print("[CORE] Bot token updated from Captain")
        except Exception as e:
            print(f"[CORE] Failed to refresh bot token from bus notification: {e}")

    all_tools = (
        twitch.get_twitch_tools()
        + random_tools
        + screenshot.get_tools()
        + communication.get_tools()
        + summary.get_tools()
        + active_events.get_tools()
        + chat_keyword.get_tools()
        + twitch_chat.get_twitch_tools()
        + memory.get_tools()
        + [WebSearchTool, WebFetchTool]
    )
    print(f"[CORE] {len(all_tools)} tools loaded")

    router = MakiRouter(
        config=config,
        all_tools=all_tools,
        inform_output=communication.inform_output,
        chatter_commands=twitch.chatter_commands,
    )

    async def _on_config(msg: dict) -> None:
        config_data = msg.get("config")
        if not isinstance(config_data, dict):
            return
        users = config_data.get("ignoredUsers")
        if isinstance(users, list):
            twitch_chat.set_ignored_users(users)
            print(f"[CORE] Ignored users updated: {sorted(twitch_chat.ignored_users)}")

        maki_cfg = config_data.get("makiConfig")
        if not isinstance(maki_cfg, dict):
            return
        prefix = maki_cfg.get("titlePrefix")
        if isinstance(prefix, str) and twitch.set_title_prefix(prefix):
            print(f"[CORE] Title prefix updated: {twitch.title_prefix!r}")
        old = deps.config
        if router.apply_config_update(maki_cfg):
            deps.config = router.config
            if _autonomous_timing(old) != _autonomous_timing(deps.config):
                autonomous.reschedule()
            memory.update_api_key(router.config.openrouter_api_key)

    def _on_summary(msg: dict) -> None:
        summary.on_summary(msg)
        active_events.on_summary(msg)

    _receiver_task = await run_receiver(
        {
            "tokenRefreshed": _on_token_refreshed,
            "control": _on_control_important,
            "config": _on_config,
            "summary": _on_summary,
        }
    )
    print("[CORE] Bus receiver started")

    wakeword = Wakeword()
    twitch_chat.on_notable_event = autonomous.fire_early
    twitch_chat.on_chat_message = chat_keyword.on_chat_message

    print("[CORE] Connecting to Twitch IRC")
    await twitch_chat.connect(asyncio.get_running_loop())

    print("[CORE] Fetching subscriber badge map")
    await twitch._lazy_init()
    twitch_chat.set_bot_login(twitch.bot_login)
    sub_badge_map = await twitch._fetch_subscriber_badge_map()
    twitch_chat.set_sub_badge_map(sub_badge_map)

    async def _cleanup():
        print("[CORE] Starting cleanup")
        _receiver_task.cancel()
        try:
            await _receiver_task
        except asyncio.CancelledError:
            pass
        await communication.inform_activated(False)
        if twitch_chat._listen_task:
            print("[CORE] Cancelling Twitch IRC listener")
            twitch_chat._listen_task.cancel()
            try:
                await twitch_chat._listen_task
                print("[CORE] Twitch IRC listener stopped")
            except asyncio.CancelledError:
                pass
        if communication.websocket:
            print("[CORE] Closing WebSocket connection")
            try:
                await communication.websocket.close()
                print("[CORE] WebSocket closed")
            except Exception:
                pass
        if twitch_chat.writer:
            print("[CORE] Closing Twitch IRC connection")
            try:
                twitch_chat.writer.close()
                await twitch_chat.writer.wait_closed()
                print("[CORE] Twitch IRC connection closed")
            except Exception:
                pass
        print("[CORE] Cleanup complete")

    triggers = [
        VadTrigger(wakeword=wakeword, communication=communication),
        autonomous,
        chat_keyword,
    ]

    arm_tasks: dict = {}
    current_priority: int = -1

    try:
        for trigger in triggers:
            arm_tasks[trigger] = asyncio.create_task(trigger.arm())

        print("[CORE] Entering orchestrator loop")

        while True:
            wait_set = list(arm_tasks.values())
            if current_task and not current_task.done():
                wait_set.append(current_task)
            done, _ = await asyncio.wait(wait_set, return_when=asyncio.FIRST_COMPLETED)

            for d in done:
                if d is current_task:
                    try:
                        d.result()
                        print("[CORE] Agent step completed successfully")
                    except asyncio.CancelledError:
                        print("[CORE] Agent step cancelled (preempted)")
                    except Exception as e:
                        console.log(f"[CORE] Step failed: {e}")
                    current_task = None
                    current_priority = -1
                    _sync_autonomous_pause()
                    try:
                        await communication.inform_activated(False)
                    except Exception:
                        pass
                    continue

                trigger = next(t for t in triggers if arm_tasks[t] is d)
                try:
                    ctx = d.result()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    print(f"[{trigger.name}] arm failed: {e}")
                    arm_tasks[trigger] = asyncio.create_task(trigger.arm())
                    continue

                if _IMPORTANT_ACTIVE:
                    print(f"[{trigger.name}] skipped — important mode active")
                    arm_tasks[trigger] = asyncio.create_task(trigger.arm())
                    continue

                if current_task is not None and ctx.priority <= current_priority:
                    print(
                        f"[CORE] {trigger.name} ignored (prio {ctx.priority} <= {current_priority})"
                    )
                else:
                    if current_task and not current_task.done():
                        print(
                            f"[CORE] Preempting in-flight run (prio {current_priority} -> {ctx.priority})"
                        )
                        current_task.cancel()
                        try:
                            await current_task
                        except asyncio.CancelledError:
                            pass
                        current_task = None
                        current_priority = -1
                        try:
                            await communication.inform_activated(False)
                        except Exception:
                            pass
                        _sync_autonomous_pause()

                    current_priority = ctx.priority
                    deps.trigger_context = ctx
                    current_task = asyncio.create_task(router.step(deps, ctx))
                    _sync_autonomous_pause()

                arm_tasks[trigger] = asyncio.create_task(trigger.arm())

    except KeyboardInterrupt:
        console.log("Quit (KeyboardInterrupt)")
    finally:
        print("[CORE] Shutting down orchestrator tasks")
        for task in arm_tasks.values():
            task.cancel()
        if current_task and not current_task.done():
            current_task.cancel()
        shutdown_tasks = list(arm_tasks.values())
        if current_task:
            shutdown_tasks.append(current_task)
        for task in shutdown_tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        await _cleanup()


@app.command()
def main():
    """
    Audio main
    """
    asyncio.run(_main())


if __name__ == "__main__":
    app()
