"""The files the install script needs, served without a login:

    GET  /api/connect/install                 the install script (install.sh), with this deploy's
                                              address filled in
    GET  /api/connect/skills/{name}.md        a coding-agent skill it installs (skills/{name}/SKILL.md)
    GET  /api/connect/skills/{name}/files     the skill's other files, one path per line
                                              (e.g. references/python.md); empty if it has none
    GET  /api/connect/skills/{name}/{path}    one of those files

Each deploy serves its own copies, so the script and skills match its version.
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from . import FILES, public_url

router = APIRouter()

SKILLS = ("tripwire-setup", "tripwire-investigate")


def skill_dir(name: str):
    if name not in SKILLS:
        raise HTTPException(404, "No such skill.")
    return FILES / "skills" / name


def extra_files(name: str) -> list[str]:
    """The skill's files besides SKILL.md, as paths relative to its folder. Only Markdown files,
    so nothing else that lands in the folder (editor backups, .DS_Store) is ever served."""
    root = skill_dir(name)
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*.md")
                  if path.is_file() and path.name != "SKILL.md")


@router.get("/api/connect/install", response_class=PlainTextResponse)
def install_script(request: Request):
    script = (FILES / "install.sh").read_text().replace("__TRIPWIRE_URL__", public_url(request))
    return PlainTextResponse(script, media_type="text/x-shellscript")


@router.get("/api/connect/skills/{name}.md", response_class=PlainTextResponse)
def skill(name: str):
    return PlainTextResponse((skill_dir(name) / "SKILL.md").read_text(), media_type="text/markdown")


@router.get("/api/connect/skills/{name}/files", response_class=PlainTextResponse)
def skill_files(name: str):
    return PlainTextResponse("".join(f"{path}\n" for path in extra_files(name)))


@router.get("/api/connect/skills/{name}/{path:path}", response_class=PlainTextResponse)
def skill_file(name: str, path: str):
    # Served only if it's in the listing, so a path can't reach outside the skill's folder.
    if path not in extra_files(name):
        raise HTTPException(404, "No such file.")
    return PlainTextResponse((skill_dir(name) / path).read_text(), media_type="text/markdown")
