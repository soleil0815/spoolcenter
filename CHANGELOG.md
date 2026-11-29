# Changelog

All notable changes to Spool Center. The release workflow turns the section
"Unreleased" into the next version; security updates (`<version>-s<n>`) are
added by the patch-day workflow.

## Unreleased

- README in German (README.de.md), linked from the English one.

## 0.2.1 – 2026-11-29

- First public release.
- Web interface in English and German.
- Printers: query by IP, driverless queues (IPP Everywhere), drivers by model
  (incl. HP hpcups), PostScript and raw; driver can be changed later.
- Sharing per queue with Bonjour/AirPrint, supply levels, jobs, log with CSV
  export, backup and restore.
- Windows deployment scripts for Group Policy and Intune, with templates.
- Local admin and optional Active Directory sign-in.
- Print log and jobs show the client's host name (DNS, or Bonjour for Macs
  and iPhones printing over link-local IPv6) instead of the raw address.
- Own logo and a print-shop look (IBM Plex, ink and paper colours).
- Browsers load changed styles and scripts right after an update (the asset
  links carry a content hash instead of a fixed version).
- Deployment page: a generated script no longer pushes the right column out
  of the window.
- Screenshots in the README, made reproducibly with simulated printers.
- Licensed under the GNU AGPL v3 or later; version, license and source link
  are shown in the interface.
