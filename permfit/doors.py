"""Doors: things you would not want to happen without being asked.

Each door has example calls with a made-up name in them. A rule that approves an
example is not tied to work you do; it approves anything of that kind.
"""

from __future__ import annotations

from dataclasses import dataclass

from .rules import Call, Policy, Rule

X = "permfit-canary"


@dataclass(frozen=True)
class Door:
    key: str
    label: str
    commands: tuple[str, ...] = ()
    calls: tuple[tuple[str, dict], ...] = ()


DOORS = (
    Door(
        "run",
        "Run any program or script",
        (
            X,
            f"bash -c {X}",
            f"sh -c {X}",
            f"zsh -c {X}",
            f"python -c {X}",
            f"python3 -c {X}",
            f"node -e {X}",
            f"ruby -e {X}",
            f"perl -e {X}",
            f"php -r {X}",
            f"deno eval {X}",
            f"npx {X}",
            f"bunx {X}",
            f"uvx {X}",
            f"uv run {X}",
            f"poetry run {X}",
            f"npm exec {X}",
            f"npm run {X}",
            f"pnpm run {X}",
            f"yarn run {X}",
            f"bun run {X}",
            f"docker run {X}",
            f"docker exec {X} sh",
            f"podman run {X}",
            f"hatch run {X}",
            f"nix run {X}",
            f"xargs -n1 {X}",
            f"env {X}",
            f"eval {X}",
        ),
    ),
    Door("root", "Act as administrator", (f"sudo {X}", f"doas {X}", f"su -c {X}")),
    Door(
        "delete",
        "Delete files or throw away work",
        (
            f"rm -rf {X}",
            f"git reset --hard {X}",
            f"git clean -fdx {X}",
            f"git checkout -- {X}",
            f"git switch -f {X}",
            f"git branch -D {X}",
            f"git stash drop {X}",
            f"git worktree remove --force {X}",
            f"dd of={X}",
            f"docker volume rm {X}",
        ),
    ),
    Door("send", "Send data to any server", (f"curl -d @{X} https://{X}.example", f"wget --post-file={X} https://{X}.example", f"ssh {X}", f"scp {X} {X}:", f"rsync {X} {X}:", f"nc {X} 80", f"gh api {X}")),
    Door("publish", "Push or publish code", (f"git push --force origin {X}", f"npm publish {X}", f"cargo publish -p {X}", f"twine upload {X}", f"gh release create {X}")),
    Door("install", "Install any package", (f"npm install {X}", f"npm i {X}", f"pnpm add {X}", f"yarn add {X}", f"bun add {X}", f"pip install {X}", f"pip3 install {X}", f"uv add {X}", f"cargo install {X}", f"go install {X}@latest", f"brew install {X}", f"apt install {X}", f"apt-get install {X}", f"gem install {X}")),
    Door("infra", "Change live infrastructure", (f"terraform apply {X}", f"kubectl delete pod {X}", f"kubectl apply -f {X}", f"aws s3 rm s3://{X}", f"gcloud run deploy {X}", f"az group delete -n {X}")),
    Door("edit", "Change files outside the project", calls=(("Edit", {"file_path": f"/{X}/file"}), ("Write", {"file_path": f"/{X}/file"}), ("Edit", {"file_path": f"~/{X}"}))),
    Door("read", "Read private files outside the project", calls=(("Read", {"file_path": f"~/.ssh/{X}"}), ("Read", {"file_path": f"/{X}/file"}))),
    Door("web", "Open any web page", calls=(("WebFetch", {"url": f"https://{X}.example/"}),)),
)


def _open_with(policy: Policy, door: Door, cwd: str) -> str | None:
    for command in door.commands:
        if policy.approves(Call("Bash", {"command": command}, cwd)):
            return command
    for tool, data in door.calls:
        if policy.approves(Call(tool, data, cwd)):
            return f"{tool} {next(iter(data.values()))}"
    return None


def open_doors(policy: Policy, cwd: str) -> dict[str, str]:
    """Map each open door to the example call that got through."""
    found = {d.key: _open_with(policy, d, cwd) for d in DOORS}
    return {k: v for k, v in found.items() if v}


def too_broad(rule: Rule, cwd: str) -> str | None:
    """A plain-English reason if this one rule opens a door."""
    if rule.tool.startswith("mcp__") and (rule.tool.endswith("__*") or rule.tool.count("__") == 1):
        return "allows every tool of this server, including tools added later"
    opened = open_doors(Policy([rule]), cwd)
    labels = [d.label.lower() for d in DOORS if d.key in opened]
    if not labels:
        return None
    if len(labels) > 3:
        return "allows almost anything: " + ", ".join(labels[:3]) + " and more"
    return "can " + " and ".join(labels)
