"""Stage prompt/skills under project temp, then install them into the workspace."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shlex
from string import Template
import sys
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.agents import prompts
from src.research.tushare_skill import API_FIELDS
from src.utils.hold_stock_io import atomic_write_text

SKILLS_DIR = Path(__file__).resolve().parents[2]/'config/skills'
WORKSPACE_TEMPLATE = SKILLS_DIR/'workspace.md'
STAGING_ROOT = Path(__file__).resolve().parents[2]/'temp'


@dataclass(frozen=True)
class PreparedWorkspace:
    workspace: Path
    prompt_dir: Path
    skills_dir: Path


def prepare_workspace(workspace, *, prompt=None, system_prompt=None, startup_prompt=None):
    """Finish staging all inputs before installing any managed workspace file."""
    root = Path(workspace).resolve()
    key = re.sub(r'[^\w.-]', '_', root.name)[:48] + '-' + hashlib.sha256(str(root).encode()).hexdigest()[:12]
    batch = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S%f') + '-' + uuid4().hex[:8]
    prepared = PreparedWorkspace(root, STAGING_ROOT/'prompt'/key/batch, STAGING_ROOT/'skills'/key/batch)
    prepared.prompt_dir.mkdir(parents=True, exist_ok=False)
    prepared.skills_dir.mkdir(parents=True, exist_ok=False)
    skills = sorted(path.parent for path in SKILLS_DIR.glob('*/SKILL.md'))
    values = {'python': shlex.quote(sys.executable), 'workspace': str(root),
              'run_date': datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()}
    for skill in skills:
        target = prepared.skills_dir/skill.name
        for source in skill.rglob('*'):
            if not source.is_file() or '__pycache__' in source.parts:
                continue
            text = source.read_text(encoding='utf-8')
            if source.suffix == '.md':
                text = Template(text).safe_substitute(values)
            atomic_write_text(target/source.relative_to(skill), text)
        if skill.name == 'tushare-data':
            atomic_write_text(target/'references/fields.json', json.dumps(API_FIELDS, ensure_ascii=False, indent=2))
    for source in prompts.PROMPT_DIR.glob('*.md'):
        atomic_write_text(prepared.prompt_dir/'templates'/source.name, source.read_text(encoding='utf-8'))
    atomic_write_text(prepared.prompt_dir/'workspace.md', workspace_instructions(root))
    for name, text in [('prompt.md', prompt), ('system_prompt.md', system_prompt), ('startup_prompt.md', startup_prompt)]:
        if text is not None:
            atomic_write_text(prepared.prompt_dir/name, text)
    _install_workspace(prepared)
    return prepared


def _install_workspace(prepared):
    """Install only from staged files; preserve unrelated user files."""
    root = prepared.workspace
    root.mkdir(parents=True, exist_ok=True)
    managed = []
    def install(source, destination):
        text = source.read_text(encoding='utf-8')
        atomic_write_text(destination, text)
        managed.append({'path':str(destination.relative_to(root)), 'source':str(source),
                        'sha256':hashlib.sha256(text.encode()).hexdigest()})
    skills = sorted(path.parent for path in prepared.skills_dir.glob('*/SKILL.md'))
    for skill in skills:
        for source in sorted(skill.rglob('*')):
            if source.is_file():
                for prefix in ('skills', '.agents/skills', '.claude/skills'):
                    install(source, root/prefix/skill.name/source.relative_to(skill))
    for source in sorted((prepared.prompt_dir/'templates').glob('*.md')):
        install(source, root/'prompts'/source.name)
    install(prepared.prompt_dir/'workspace.md', root/'prompts/workspace.md')
    for name in ('prompt.md', 'system_prompt.md', 'startup_prompt.md'):
        source = prepared.prompt_dir/name
        if source.is_file():
            install(source, root/name)
    manifest = {'rendered_at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                'workspace':str(root), 'staging_prompt_dir':str(prepared.prompt_dir),
                'staging_skills_dir':str(prepared.skills_dir),
                'skills':[skill.name for skill in skills], 'managed_files':managed}
    content = json.dumps(manifest, ensure_ascii=False, indent=2)
    for path in (root/'skills_manifest.json', prepared.prompt_dir/'manifest.json',
                 prepared.prompt_dir.parent/'latest.json', prepared.skills_dir.parent/'latest.json'):
        atomic_write_text(path, content)


def render_workspace(workspace, *, startup_prompt=None):
    """Compatibility entry for pre-collection rendering; return the installed root."""
    return prepare_workspace(workspace, startup_prompt=startup_prompt).workspace


def workspace_instructions(workspace):
    return Template(WORKSPACE_TEMPLATE.read_text(encoding='utf-8')).substitute(
        workspace=str(Path(workspace).resolve()), python=shlex.quote(sys.executable)).strip()


def claude_skill_permission():
    return f'Bash({shlex.quote(sys.executable)} skills/tushare-data/scripts/query.py *)'
