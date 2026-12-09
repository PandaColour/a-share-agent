"""Separate fixed template fingerprints from the actually staged CLI input."""
import hashlib
import json
from .prompts import PROMPT_DIR


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def prompt_audit(role, message, staged_prompt, system_prompt, template_dir=PROMPT_DIR):
    # Inventory includes all editable rules, not a claim every file was consumed.
    templates = {p.name: digest(p.read_text(encoding='utf-8')) for p in sorted(template_dir.glob('*.md'))}
    return {'role': role, 'templates': templates, 'inventory_scope': 'all agent prompt templates',
            'template_bundle_sha256': digest(json.dumps(templates, sort_keys=True)),
            'message_sha256': digest(message), 'staged_prompt_sha256': digest(staged_prompt),
            'system_prompt_sha256': digest(system_prompt)}
