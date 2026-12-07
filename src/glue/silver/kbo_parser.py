"""KBO original table-row parser; preserves file ordering for omitted date cells.

This adapter requires a verified manifest (uri, year, classification, rows).
No S3 path or source schema is assumed until the actual raw upload is available.
"""
import html
import re
from datetime import datetime, date
from urllib.parse import urlparse, parse_qs


def plain(value):
    return html.unescape(re.sub(r"<[^>]*>", "", value or "")).strip()


def parse_rows(records, year, classification):
    current_date = None
    output = []
    counts = dict(input=len(records), period=0, travel=0, outside=0, classification=0, cancelled=0)
    for record in records:
        cells = record.get("row")
        if not isinstance(cells, list) or any(not isinstance(c, dict) for c in cells):
            raise ValueError("KBO raw schema needs row: [{Class, Text}, ...]; verify uploaded sample")
        day = next((plain(c.get("Text")) for c in cells if c.get("Class") == "day"), "")
        if day:
            match = re.search(r"(\d{1,2})[./-](\d{1,2})", day)
            if not match:
                raise ValueError(f"Invalid KBO date cell: {day}")
            current_date = date(int(year), int(match[1]), int(match[2]))
        if current_date is None:
            raise ValueError("KBO first row has no date; cannot forward-fill across files")
        if current_date < date(2023, 7, 1):
            counts["period"] += 1
            continue
        texts = [plain(c.get("Text")) for c in cells]
        combined = " ".join(texts)
        if "이동일" in combined:
            counts["travel"] += 1
            continue
        venues = [t for t in texts if t in ("잠실", "고척")]
        if not venues:
            counts["outside"] += 1
            continue
        if classification != "0_9_6":
            counts["classification"] += 1
            continue
        if len(venues) != 1:
            raise ValueError("KBO venue is ambiguous")
        links = [html.unescape(m) for c in cells if c.get("Class") == "relay"
                 for m in re.findall(r'''href\s*=\s*["']([^"']+)["']''', c.get("Text", ""), re.I)]
        game_id, game_day = None, None
        for link in links:
            params = {k.lower():v for k,v in parse_qs(urlparse(link).query).items()}
            if "gameid" in params:
                game_id = params["gameid"][0]
                game_day = params.get("gamedate", [None])[0]
                break
        score_present = any(c.get("Class") in ("play", "score")
                            and re.search(r"\d+\s*[:：]\s*\d+", plain(c.get("Text"))) for c in cells)
        cancellation = any(word in combined for word in ("취소", "미개최", "우천", "노게임"))
        if not game_id and not score_present and cancellation:
            counts["cancelled"] += 1
            continue
        if not game_id or not game_day:
            raise ValueError("KBO played game needs gameId and gameDate in relay link; verify raw format")
        normalized = re.sub(r"[^0-9]", "", game_day)
        if normalized != current_date.strftime("%Y%m%d"):
            raise ValueError("KBO link date and forward-filled table date disagree")
        clock = next((plain(c.get("Text")) for c in cells if c.get("Class") == "time"), "")
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", clock)
        if not match or clock == "00:00":
            raise ValueError(f"Invalid scheduled KBO time: {clock}")
        stamp = datetime.combine(current_date, datetime.strptime(clock, "%H:%M").time())
        output.append({"game_id":game_id,"game_date":current_date,
                       "venue":venues[0],"scheduled_start_kst":stamp})
    return output, counts
