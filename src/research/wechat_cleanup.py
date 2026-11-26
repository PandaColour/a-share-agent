"""Remove article-only temporary artifacts, preserving market and stock research."""
import json
import shutil
from pathlib import Path


def cleanup_article_work(work):
    from src.agents.skill_workspace import STAGING_ROOT
    work = Path(work).resolve()
    for key in (STAGING_ROOT/'prompt').glob('*'):
        manifest = key/'latest.json'
        if not manifest.is_file():
            continue
        try:
            workspace = Path(json.loads(manifest.read_text())['workspace']).resolve()
        except (ValueError, KeyError, OSError):
            continue
        if workspace == work or workspace.is_relative_to(work):
            shutil.rmtree(key)
            skills = STAGING_ROOT/'skills'/key.name
            if skills.is_dir():
                shutil.rmtree(skills)
    if work.is_dir():
        shutil.rmtree(work)


def remove_legacy_article_outputs(root):
    """Only obsolete article formats, never files outside 自媒体."""
    folder = Path(root)/'自媒体'
    for path in folder.iterdir() if folder.is_dir() else ():
        if path.is_file() and path.suffix.lower() in {'.json','.md','.html','.pdf','.png'}:
            path.unlink()
