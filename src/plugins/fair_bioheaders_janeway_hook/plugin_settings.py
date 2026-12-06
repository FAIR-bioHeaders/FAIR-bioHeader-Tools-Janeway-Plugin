# MPL-2.0
"""Janeway-native plugin registration for the FAIR bioHeaders article_sidebar hook."""
PLUGIN_NAME = "FAIR bioHeaders article sidebar"
SHORT_NAME = "fair_bioheaders_janeway_hook"
DESCRIPTION = "Render FH* microdata table + Rust-bound download on Janeway articles."
AUTHOR = "FAIR-bioHeaders contributors"
VERSION = "0.0.1"
JANEWAY_VERSION = "1.8.4"

def install():
    return None

def hook_registry():
    return {
        "article_sidebar": {
            "module": "plugins.fair_bioheaders_janeway_hook.hooks",
            "function": "article_sidebar",
            "name": PLUGIN_NAME,
        }
    }
