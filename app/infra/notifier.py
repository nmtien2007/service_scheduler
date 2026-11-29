import logging

log = logging.getLogger("notifications")


class LoggingNotifier:
    async def notify_confirmed(self, payload: dict) -> None:
        log.info("appointment confirmed: %s", payload)
