"""Regenerates CUSTOMIZING.md from app/settings_schema.py. Run: python tools/gen_customizing.py"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.settings_schema import GROUPS, SETTINGS  # noqa: E402

HEAD = """# Customizing incident-monitor

There are two kinds of settings.

**1. Startup settings in `.env`.** The containers need these before the database exists. Edit them with
`nano .env`, then run `bash start.sh`. Updates never change your `.env`; after an update, compare it with
`.env.example` for new lines.

| Setting | What it does | Default |
| --- | --- | --- |
| `SERVER_NAME` | The name people type to reach this server. Used for the self-signed certificate. | (you set it) |
| `HTTPS_PORT` | The HTTPS port browsers use. | 10443 |
| `HTTP_PORT` | A plain-HTTP port that only redirects to HTTPS. Blank keeps it off. | blank |
| `LISTEN_ADDRESS` | Listen on one server address only. Blank listens on all. | blank |
| `TZ` | Time zone for container clocks and logs. | America/New_York |

If you change `SERVER_NAME` after the first start, delete `certs/server.crt` and `certs/server.key` so a new
certificate is made, then run `bash start.sh`.

**2. Everything else is stored in the database** and changed by an admin on **Admin > Settings**. Only settings
you change are stored, so improved defaults in later releases reach you automatically. Settings marked 🔒 ask
for your MFA code again. Invalid values are refused with the reason. From the server you can list them with
`bash show-settings.sh` and put one back to its default with `bash reset-setting.sh NAME`.

## Branding files

Put logo or icon files in the `branding/` folder (see `branding/README.md`), then type the file name in the
Logo file or Icon setting.

## Permitted guest networks

Networks allowed to view without signing in are managed on **Admin > Access**, not on the Settings page.
See README.md, "Viewing without sign-in".

## Database settings
"""


def fmt(v):
    if v == "" or v is None:
        return "blank"
    if isinstance(v, bool):
        return "on" if v else "off"
    return str(v)


def build() -> str:
    out = [HEAD]
    for g in GROUPS:
        out.append(f"\n### {g}\n\n| Name on the page | Setting name | What it does | Default | Allowed |\n| --- | --- | --- | --- | --- |")
        for s in SETTINGS:
            if s.group != g:
                continue
            if s.kind == "int":
                allowed = f"{s.min} to {s.max}"
            elif s.kind == "choice":
                allowed = ", ".join(s.choices)
            elif s.kind == "bool":
                allowed = "on or off"
            else:
                allowed = {"text": f"up to {s.maxlen} characters", "icon": "an emoji or a branding file name",
                           "color": "a colour like #2f6fdf", "email": "an email address or blank",
                           "url_tiles": "an https address with {z}, {x} and {y}", "cidr_list": "addresses or networks, comma separated",
                           "brand_file": "a .png, .jpg, .webp or .svg file in branding/"}[s.kind]
            lock = " 🔒" if s.sensitive else ""
            out.append(f"| {s.label}{lock} | `{s.key}` | {s.help} | {fmt(s.default)} | {allowed} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    Path(__file__).resolve().parents[1].joinpath("CUSTOMIZING.md").write_text(build(), encoding="utf-8")
    print("CUSTOMIZING.md written")
