"""Auto-off rule of the GPU engine (server and Colab): it costs money / Colab time only while it runs.

Stop when no job is running AND (the laptop's last heartbeat is older than HEARTBEAT_OFF_S, or nothing has happened for
IDLE_OFF_S since the engine started or the last job ended). Never during a running job."""
HEARTBEAT_OFF_S = 10 * 60
IDLE_OFF_S = 30 * 60


def should_stop(now: float, last_heartbeat: float, last_activity: float, busy: bool,
                heartbeat_off_s: float = HEARTBEAT_OFF_S, idle_off_s: float = IDLE_OFF_S) -> str:
    """'' = keep running, else the reason to stop (in words)."""
    if busy:
        return ""
    if now - last_heartbeat >= heartbeat_off_s:
        return f"no heartbeat from the laptop for {int((now - last_heartbeat) // 60)} min"
    if now - last_activity >= idle_off_s:
        return f"no job for {int((now - last_activity) // 60)} min"
    return ""
