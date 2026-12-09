"""Validated execution window, independent of the startup grace."""
def timeouts(raw):
    hard=raw.get("run_timeout_seconds",720)
    if type(hard) is not int or not 60<=hard<=3600:
        raise ValueError("run_timeout_seconds must be 60..3600")
    soft=raw.get("soft_timeout_seconds",min(540,round(hard*.75)))
    if type(soft) is not int or not 30<=soft<hard:
        raise ValueError("soft_timeout_seconds must be 30..run_timeout_seconds-1")
    return hard,soft
