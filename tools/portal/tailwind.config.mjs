/**
 * Tailwind configuration for the portal's build-time CSS (ADR-015).
 *
 * `content` is deliberately absent: tailwind-build.mjs sets it to exactly the
 * files esbuild bundled (its metafile inputs), so the CSS is generated from the
 * code that ships and no glob can drift away from it.
 *
 * darkMode: dark mode is `<html data-theme>` alone; the class `dark` is never
 * set. The variant below never matches (`:not(*)`), so a `dark:` class would
 * generate a rule no element can match. Left unset, Tailwind's default
 * (`media`) would make it follow the OS colour scheme instead of the theme
 * toggle. The build fails on any `:not(*)` rule in the output
 * (tailwind-build.mjs), and the jsx-no-dark-variant hook keeps `dark:` out of
 * the source.
 */
export default {
  darkMode: ['variant', '&:not(*)'],
};
