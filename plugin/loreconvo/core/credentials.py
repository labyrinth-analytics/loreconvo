"""Plugin build of the credentials seam (SH-109188). Generated into plugin/ only.

The Claude plugin never reads a key from the user's shell. The one summarizer
key arrives as the sensitive userConfig setting `summarizer_api_key`, which
Claude Code exports to hooks and to the server as the plugin option variable
below. It applies to the default Anthropic backend only (the key variable
LORECONVO_ANTHROPIC_API_KEY); every other key variable reads as unset, so the
setting can never be sent to a different provider.
"""

import os

SETTING_ENV = "CLAUDE_PLUGIN_OPTION_SUMMARIZER_API_KEY"
_ANTHROPIC_KEY_ENV = "LORECONVO_ANTHROPIC_API_KEY"


def summarizer_key(env_name):
    """The summarizer setting for the Anthropic key variable; '' otherwise.

    An unfilled setting can reach the process as the literal text
    ${user_config.summarizer_api_key}; that counts as unset.
    """
    if env_name != _ANTHROPIC_KEY_ENV:
        return ""
    value = os.environ.get(SETTING_ENV, "").strip()
    return "" if value.startswith("${") else value
