# Flatpickr in Trac Moon

This directory contains the browser source from [Flatpickr 4.6.13](https://github.com/flatpickr/flatpickr/tree/v4.6.13), with changes for Trac Moon. The MIT license ships alongside the bundled script in [flatpickr-LICENSE.md](../../trac/htdocs/js/flatpickr-LICENSE.md).

Dates are handled as wall-clock time in the UTC fields of `Date`, instead of the local fields used upstream. The browser's time zone and daylight saving time therefore never change a displayed or entered time. Pass `Date` objects to the calendar in the same form.

The vendored build retains single-date selection, optional time selection, keyboard navigation, and localization. It omits Internet Explorer fallbacks, the native mobile-input fallback, jQuery and prototype registration, plugin registration, and multiple-date and range selection. The light and dark styles come from the upstream distribution, with the unused range rules and Microsoft-prefixed declarations removed.

Regenerate the checked-in assets from the repository root with Bun. The checked-in script was built with Bun 1.5.0 and the stylesheets with Bun 1.4.5; other versions can produce different output.

```sh
bun build contrib/flatpickr/index.ts --target=browser --format=iife --minify \
  --banner='/*! Flatpickr 4.6.13 (Trac Moon build), MIT. See flatpickr-LICENSE.md. */' \
  --outfile=trac/htdocs/js/flatpickr.js
bun build contrib/flatpickr/style/flatpickr.css contrib/flatpickr/style/flatpickr-dark.css \
  --target=browser --minify --outdir=trac/htdocs/css
```
