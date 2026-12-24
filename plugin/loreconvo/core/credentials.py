"""Plugin build of the credentials seam (SH-109188, SH-109288). Generated into plugin/ only.

The Claude plugin never reads a key or a summarizer choice from the user's
shell. Four userConfig settings (api_type, model, base_url, api_key) reach the
process as plugin option variables; this module is the ONLY reader.

The one key setting feeds exactly one variable, LORECONVO_SUMMARIZER_API_KEY,
which only the explicit provider+model backend reads. The legacy Anthropic key
variable always reads as unset, so the setting can never reach a provider the
user did not name.
"""

import os
import re

SETTING_ENV = "CLAUDE_PLUGIN_OPTION_SUMMARIZER_API_KEY"
_SIMPLE_KEY_ENV = "LORECONVO_SUMMARIZER_API_KEY"

# Explicit allowlist: backend variable -> plugin option variable. Keys equal
# the SIMPLE_ENV_* constants in summarizer_backends (a parity test iterates
# those constants, so a new name fails until it is mapped here).
_SETTING_ENV = {
    "LORECONVO_SUMMARIZER_API_TYPE": "CLAUDE_PLUGIN_OPTION_SUMMARIZER_API_TYPE",
    "LORECONVO_SUMMARIZER_MODEL": "CLAUDE_PLUGIN_OPTION_SUMMARIZER_MODEL",
    "LORECONVO_SUMMARIZER_BASE_URL": "CLAUDE_PLUGIN_OPTION_SUMMARIZER_BASE_URL",
}

_PLACEHOLDER_RE = re.compile(r"^\$\{user_config\.[a-z_]+\}$")


def _clean(value):
    """'' for unset or an unfilled placeholder; ValueError for any other
    substitution-like text (fail closed); the stripped value otherwise."""
    value = value.strip()
    if _PLACEHOLDER_RE.match(value):
        return ""
    if "${" in value:
        raise ValueError("malformed plugin setting value")
    return value


def summarizer_setting(env_name):
    """The plugin setting behind backend variable `env_name`. A name outside
    the allowlist raises ValueError (a mapping defect, never 'unset')."""
    option = _SETTING_ENV.get(env_name)
    if option is None:
        raise ValueError("no plugin setting maps to %s" % env_name)
    return _clean(os.environ.get(option, ""))


def summarizer_key(env_name):
    """The key setting for LORECONVO_SUMMARIZER_API_KEY; '' for every other name.

    An unfilled setting can reach the process as the literal text
    ${user_config.summarizer_api_key}; that counts as unset.
    """
    if env_name != _SIMPLE_KEY_ENV:
        return ""
    value = os.environ.get(SETTING_ENV, "").strip()
    return "" if value.startswith("${") else value
