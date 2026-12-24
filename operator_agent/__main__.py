"""Start the agent and wait for Sim Hours:  python -m operator_agent"""
import asyncio
import threading

from .executor import Executor
from .front_door import FrontDoor
from .model import Model
from .registry import Registry
from .relay import Relay, log
from .store import Store


def main() -> None:
    store, reg = Store(), Registry()
    for name, why in reg.rejected.items():
        log(f"registry entry refused: {name}: {why}")
    door = FrontDoor(Executor(store, reg, Model(store)))
    relay = Relay(door)

    def back() -> None:
        try:
            log(f"resume: {door.resume()} unfinished events")
        except Exception as e:
            log(f"resume failed: {type(e).__name__}: {e}")
    threading.Thread(target=back, daemon=True).start()
    try:
        asyncio.run(relay.run())
    except KeyboardInterrupt:
        log("stopped by the user")


if __name__ == "__main__":
    main()
