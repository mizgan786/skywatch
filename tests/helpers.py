from skywatch.pipeline import Session


def t(h, m=0):
    return h * 60 + m


def run(frames):
    """frames: [(minute, text, location)] -> (session, {minute: result})"""
    s = Session()
    out = {}
    for minute, text, loc in frames:
        out[minute] = s.ingest(minute, text=text, location=loc)
    return s, out


def alerts_of(res):
    return res["alerts"]
