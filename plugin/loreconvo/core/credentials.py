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
_BACKEND_ENV = "LORECONVO_SUMMARIZER_BACKEND"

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
    if env_name == _BACKEND_ENV:
        return ""  # no plugin setting chooses a backend id; the shell must not
    option = _SETTING_ENV.get(env_name)
    if option is None:
        raise ValueError("no plugin setting maps to %s" % env_name)
    return _clean(os.environ.get(option, ""))


def summarizer_key(env_name):
    """The key setting for LORECONVO_SUMMARIZER_API_KEY; '' for every other name.

    An unfilled setting can reach the process as the literal text
    ${user_config.summarizer_api_key}; that counts as unset. Any other "${"
    raises ValueError, so a half-filled value is never sent.
    """
    if env_name != _SIMPLE_KEY_ENV:
        return ""
    return _clean(os.environ.get(SETTING_ENV, ""))


def setting_name(env_name):
    """How to name the setting behind `env_name` to the user: the plugin
    setting they can change, not a variable this build ignores."""
    option = SETTING_ENV if env_name == _SIMPLE_KEY_ENV else _SETTING_ENV.get(env_name)
    if option is None:
        return env_name
    return "the %s plugin setting" % option[len("CLAUDE_PLUGIN_OPTION_"):].lower()
