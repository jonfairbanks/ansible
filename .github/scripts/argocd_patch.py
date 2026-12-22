"""Update the Ansible pin from stable Argo CD release tags on stdin."""

import re
import sys
from pathlib import Path

PIN = re.compile(r"^    argocd_version: (v[0-9]+\.[0-9]+\.[0-9]+)$", re.MULTILINE)


def select_patch(current, tags):
    series, patch = current.rsplit(".", 1)
    pattern = re.compile(re.escape(series) + r"\.(0|[1-9][0-9]*)")
    latest = int(patch)
    for tag in tags:
        if match := pattern.fullmatch(tag.strip()):
            latest = max(latest, int(match[1]))
    return f"{series}.{latest}"


if __name__ == "__main__":
    path = Path("k3s/argocd.yaml")
    source = path.read_text()
    (current,) = PIN.findall(source)
    target = select_patch(current, sys.stdin)
    if target != current:
        path.write_text(PIN.sub(f"    argocd_version: {target}", source))
        print(target)
