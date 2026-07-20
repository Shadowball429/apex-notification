"""Lambda entry point for the periodic poller.

Invoked by EventBridge Scheduler on a fixed cadence (see PollSchedule in
template.yaml). Runs exactly one polling pass per invocation; reserved
concurrency of 1 prevents overlapping passes.
"""
import asyncio
import logging

from ..poller import poll_once

log = logging.getLogger("poller.handler")


def handler(event, context):
    notifications = asyncio.run(poll_once())
    log.info("poll pass complete, notifications=%s", notifications)
    return {"notifications": notifications}
