"""Resolve owner-configured secret references without persisting their values."""
import json
import os
from pathlib import Path


def validate_ref(ref):
    if not isinstance(ref, dict) or set(ref) - {'env', 'file', 'path'}:
        raise ValueError('Invalid credential reference')
    if ('env' in ref) == ('file' in ref):
        raise ValueError('Choose an environment variable or a secret file')
    key = ref.get('env', ref.get('file'))
    if not isinstance(key, str) or not key or len(key) > 4096:
        raise ValueError('Invalid credential reference')
    if 'path' in ref and ('file' not in ref or not isinstance(ref['path'], list) or not ref['path'] or any(not isinstance(k, str) for k in ref['path'])):
        raise ValueError('JSON credential path must be a list of keys')


def resolve(ref):
    validate_ref(ref)
    try:
        if 'env' in ref:
            value = os.environ[ref['env']]
        else:
            path = Path(ref['file']).expanduser()
            if path.stat().st_size > 1024 * 1024:
                raise ValueError('Credential file is too large')
            value = path.read_text()
            if 'path' in ref:
                value = json.loads(value)
                for key in ref['path']:
                    value = value[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 16384:
            raise ValueError('Credential value must be nonempty text')
        return value.strip()
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('Configured credential reference is unavailable') from exc
