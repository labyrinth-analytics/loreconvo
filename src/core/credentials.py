"""The one place LoreConvo reads the summarizer API key (SH-109188).

Source and PyPI builds read the key from the environment variable the backend
names. The Claude plugin build REPLACES this file with a variant that reads
only the plugin's sensitive userConfig setting (see
scripts/lib/plugin_overlays/loreconvo/). Callers must go through
summarizer_key(); a direct os.environ read of a key variable elsewhere in the
shipped tree is a defect that scripts/check_plugin_credentials.py reports.
"""

import os


def summarizer_key(env_name):
    """The key stored under env var `env_name`, or '' when unset."""
    return os.environ.get(env_name, "")
