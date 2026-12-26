# Optional browser QA

The app needs only Python. The browser checks also need Node.js and Playwright,
and some need @axe-core/playwright. Install them in your own development
environment. They are not app dependencies.

Scripts look for modules in the checkout's node_modules. Set
OMAKASE_QA_NODE_MODULES to use another folder. OMAKASE_QA_PYTHON can name a
Python with the locked app dependencies; otherwise the script uses .venv.

The bundled Playwright Chromium is the default. Set OMAKASE_QA_BROWSER_EXECUTABLE
to use another Chromium. CI sets OMAKASE_QA_BROWSER_CHANNEL to msedge.

```sh
node scripts/check_pages.cjs
node scripts/check_behaviour.cjs
```

Both start the demo server themselves with generated pictures and stop it when
they finish. Screenshots and report.json go to a folder under the temporary
directory; OMAKASE_PAGES_QA_OUTPUT and OMAKASE_BEHAVIOUR_QA_OUTPUT change it.
[Quality gates](QUALITY.md) lists what each one checks. To look at the demo
yourself, see [Showcase](showcase.md). Do not point checks at a production
database, and do not read them as proof that a live provider works.

## Navigation performance

From Home, use the actual Anime and For You navigation links. Compare at least
five paired runs on the same account, browser, connection and cache state. Record
median navigation TTFB and LCP for each destination. For You also needs a separate
time to usable recommendations because its first paint and catalog reads are
independent. Compare warm and cold catalog runs separately.

Use 2 seconds median TTFB for Anime and 1 second for the For You shell as
production regression budgets. Aim for 2.5 seconds median LCP on both with warm
artwork, and keep third-party catalog work outside the initial For You response.
For local changes, the regression tests enforce one rich Anime projection and
zero catalog or AI calls in the initial For You request.
