#!/usr/bin/env python3
"""iCloud Calendar over CalDAV using Muse credential surrogates.

Two registered credentials hold the same Authorization header value:
custom.icloud-calendar for caldav.icloud.com (discovery) and
one custom.icloud-calendar-pNNN per account shard host Apple returns (calendar data).
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

DISCOVERY_HOST = "caldav.icloud.com"
DISCOVERY_PROVIDER = "custom.icloud-calendar"
def provider_for(host):
    if host == DISCOVERY_HOST:
        return DISCOVERY_PROVIDER
    m = re.fullmatch(r"(p\d+)-caldav\.icloud\.com", host or "")
    if m:
        return f"custom.icloud-calendar-{m.group(1)}"
    return None
DAV = "{DAV:}"
CAL = "{urn:ietf:params:xml:ns:caldav}"
CS = "{http://calendarserver.org/ns/}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused; verify the endpoint")


def request(method, url, body=None, depth=None, content_type="application/xml; charset=utf-8", extra=None):
    host = urllib.parse.urlsplit(url).hostname
    provider = provider_for(host)
    if provider is None:
        raise RuntimeError(f"no credential registered for iCloud shard host {host}")
    headers = {"User-Agent": "Muse-CalDAV-Client/1.0"}
    if body is not None:
        headers["Content-Type"] = content_type
    if depth is not None:
        headers["Depth"] = str(depth)
    if extra:
        headers.update(extra)
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    add_surrogate_to_request(req, provider, allowed_hosts=[host])
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), e.headers


def propfind(url, props, depth=0):
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" '
        'xmlns:CS="http://calendarserver.org/ns/"><prop>' + props + "</prop></propfind>"
    ).encode()
    status, text, _ = request("PROPFIND", url, body, depth=depth)
    if status not in (200, 207):
        raise RuntimeError(f"PROPFIND {url} returned HTTP {status}")
    return ET.fromstring(text)


def discover_home():
    root = propfind(f"https://{DISCOVERY_HOST}/", "<current-user-principal/>")
    principal = root.find(f".//{DAV}current-user-principal/{DAV}href").text
    root = propfind(
        urllib.parse.urljoin(f"https://{DISCOVERY_HOST}/", principal),
        "<C:calendar-home-set/>",
    )
    return root.find(f".//{CAL}calendar-home-set/{DAV}href").text


def list_calendars(home):
    root = propfind(
        home,
        "<displayname/><resourcetype/><C:supported-calendar-component-set/>"
        "<CS:getctag/><current-user-privilege-set/>",
        depth=1,
    )
    calendars = []
    for resp in root.findall(f"{DAV}response"):
        href = resp.findtext(f"{DAV}href")
        types = [el.tag for el in resp.findall(f".//{DAV}resourcetype/*")]
        if f"{CAL}calendar" not in types:
            continue
        name = resp.findtext(f".//{DAV}displayname") or href
        components = [
            el.get("name")
            for el in resp.findall(f".//{CAL}supported-calendar-component-set/{CAL}comp")
        ]
        privileges = [el.tag.split("}")[-1] for el in resp.findall(f".//{DAV}privilege/*")]
        calendars.append(
            {
                "name": name,
                "url": urllib.parse.urljoin(home, href),
                "components": components,
                "writable": "write-content" in privileges or "write" in privileges,
            }
        )
    return calendars


def parse_ics(text):
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    events = []
    current = None
    for line in unfolded.splitlines():
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT" and current is not None:
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            name = key.split(";")[0]
            if name in ("SUMMARY", "DTSTART", "DTEND", "LOCATION", "UID", "RRULE"):
                current[name.lower()] = value
                if name in ("DTSTART", "DTEND") and "TZID=" in key:
                    current[name.lower() + "_tzid"] = key.split("TZID=")[1].split(";")[0]
    return events


def list_events(calendar_url, start, end):
    fmt = "%Y%m%dT%H%M%SZ"
    body = f'''<?xml version="1.0" encoding="utf-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop><D:getetag/><C:calendar-data/></D:prop>
  <C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT">
    <C:time-range start="{start.strftime(fmt)}" end="{end.strftime(fmt)}"/>
  </C:comp-filter></C:comp-filter></C:filter>
</C:calendar-query>'''.encode()
    status, text, _ = request("REPORT", calendar_url, body, depth=1)
    if status not in (200, 207):
        raise RuntimeError(f"REPORT {calendar_url} returned HTTP {status}")
    root = ET.fromstring(text)
    events = []
    for resp in root.findall(f"{DAV}response"):
        data = resp.findtext(f".//{CAL}calendar-data")
        if data:
            for event in parse_ics(data):
                event["href"] = resp.findtext(f"{DAV}href")
                events.append(event)
    return events


def escape_ics(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def create_event(calendar_url, summary, start, end, description=""):
    uid = f"{uuid.uuid4()}@muse"
    fmt = "%Y%m%dT%H%M%SZ"
    now = datetime.now(timezone.utc).strftime(fmt)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Muse//iCloud CalDAV//PL",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now}",
        f"DTSTART:{start.strftime(fmt)}",
        f"DTEND:{end.strftime(fmt)}",
        f"SUMMARY:{escape_ics(summary)}",
    ]
    if description:
        lines.append(f"DESCRIPTION:{escape_ics(description)}")
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    url = urllib.parse.urljoin(calendar_url, uid.split("@")[0] + ".ics")
    status, text, _ = request(
        "PUT", url, "\r\n".join(lines).encode(), content_type="text/calendar; charset=utf-8",
        extra={"If-None-Match": "*"},
    )
    if status not in (200, 201, 204):
        raise RuntimeError(f"PUT {url} returned HTTP {status}: {text[:300]}")
    status, text, _ = request("GET", url)
    if status != 200 or uid not in text:
        raise RuntimeError(f"created event could not be read back (HTTP {status})")
    return {"uid": uid, "url": url, "summary": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("calendars")
    events = sub.add_parser("events")
    events.add_argument("--start", required=True, help="ISO datetime with offset")
    events.add_argument("--end", required=True, help="ISO datetime with offset")
    events.add_argument("--calendar", help="calendar name filter")
    create = sub.add_parser("create-event")
    create.add_argument("--calendar", required=True, help="calendar name")
    create.add_argument("--summary", required=True)
    create.add_argument("--start", required=True, help="ISO datetime with offset")
    create.add_argument("--end", required=True, help="ISO datetime with offset")
    create.add_argument("--description", default="")
    args = parser.parse_args()

    home = discover_home()
    calendars = list_calendars(home)
    if args.command == "calendars":
        print(json.dumps({"home": home, "calendars": calendars}, ensure_ascii=False, indent=2))
    elif args.command == "events":
        start = datetime.fromisoformat(args.start).astimezone(timezone.utc)
        end = datetime.fromisoformat(args.end).astimezone(timezone.utc)
        out = []
        for cal in calendars:
            if "VEVENT" not in cal["components"]:
                continue
            if args.calendar and cal["name"] != args.calendar:
                continue
            for event in list_events(cal["url"], start, end):
                event["calendar"] = cal["name"]
                out.append(event)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.command == "create-event":
        match = [c for c in calendars if c["name"] == args.calendar]
        if len(match) != 1:
            parser.error(f"calendar {args.calendar!r} matched {len(match)} calendars")
        start = datetime.fromisoformat(args.start).astimezone(timezone.utc)
        end = datetime.fromisoformat(args.end).astimezone(timezone.utc)
        print(json.dumps(
            create_event(match[0]["url"], args.summary, start, end, args.description),
            ensure_ascii=False, indent=2,
        ))


if __name__ == "__main__":
    main()
