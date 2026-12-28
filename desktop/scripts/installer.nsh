; electron-builder keeps a copy of the installer, 500 MB, for its own updater. SimpleCut doesn't use that.
!macro customInstall
  Delete "$LOCALAPPDATA\${APP_INSTALLER_STORE_FILE}"
  RMDir "$LOCALAPPDATA\simplecut-desktop-updater"
!macroend
