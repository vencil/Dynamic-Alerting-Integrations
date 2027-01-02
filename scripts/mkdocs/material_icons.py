"""mkdocs hook — draw `:material-*:` icon shortcodes as inline SVGs.

pymdownx's own emoji index does not know Material's icon sets, so a page that
wrote `:material-rocket:` showed those characters. Material ships an index and
a generator that do; this hook puts them in for the build.

They are set here and not as `!!python/name:` values in mkdocs.yml because that
file is also read by lint hooks (`_lib_doc_yaml_inventory.py`) in environments
without Material: naming its module there makes the whole file unreadable.
`check_docs_site_loads.py` rule 5 fails a built page that still shows a
shortcode.
"""

from __future__ import annotations

from material.extensions.emoji import to_svg, twemoji


def on_config(config):
    config["mdx_configs"].setdefault("pymdownx.emoji", {}).update(
        emoji_index=twemoji, emoji_generator=to_svg)
    return config
