# Release notes

## 2027.01.01 - NBT AACP by Slaider (branding and version)

- The product is called **NBT AACP by Slaider** everywhere a user sees a name: the iDrive Settings > About page, the web
  page (title, logo, Information tab, Updates tab) and the installer texts. Contact: @mrSlaider.
- iDrive Settings > About shows: NBT AACP by Slaider / CarPlay and Android Auto for BMW NBT / Contact: @mrSlaider /
  Version: 2027.01.01, then the two slots (slot A, slot B, the one in use marked) and the reboot button, as before.
- The web Information tab no longer shows the repository address, commit, dirty flag or build folder. It shows the
  release number, the installed package and a link to **Licenses** (the notices of the third-party parts the product
  contains; NOTICE.md and LICENSE in the source tree are unchanged).
- The web page has its own logo (`static/logo.svg`); the broken image is gone. The page loads nothing from the
  internet, except the Route tab's map tiles and route service, which are online services by nature.
- One release number: the file `VERSION`. The installer's technical version (`<VERSION>-<label>-<commit8>+CLEAN` or
  `+DIRTY-<fingerprint>`, never CLEAN for uncommitted work) stays in `slot-?/version` and in the release manifest to tell
  builds apart; screens show only the part before the first `-`. Support details (technical slot versions, web server
  commit, build time) are at `/build-info.txt` after login; no page links to it.
- Route tab: the map tiles (OpenStreetMap) and the route planner (OSRM) are an optional online-only feature. Every other
  page works without internet. Offline, the map shows blank tiles and the planner says "No route: ..."; nothing breaks.
- The Updates page log, the web update result and the installer's window and log name the release (2027.01.01), not the
  technical version; `slot-?/version` keeps the technical one.
