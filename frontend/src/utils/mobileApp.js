/**
 * True inside the Android app's WebView, which names itself in the user agent.
 * The app has its own menu, so the web UI's navigation is left out there.
 */
export const inMobileApp = () =>
  typeof navigator !== "undefined" && /\bGuaardvarkMobile\//.test(navigator.userAgent);
