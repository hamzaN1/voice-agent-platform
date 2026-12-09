import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Cheap gate on cookie presence only. The API is the authority: a stale
// cookie gets a 401 there and the client sends the user to /login.
const SESSION_COOKIE = "vap_session";
const AUTH_PAGES = ["/login", "/signup"];

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const hasSession = request.cookies.has(SESSION_COOKIE);

  if (!hasSession && !AUTH_PAGES.includes(pathname) && !pathname.startsWith("/invite/")) {
    const url = new URL("/login", request.url);
    if (pathname !== "/") url.searchParams.set("next", pathname + search);
    return NextResponse.redirect(url);
  }
  if (hasSession && AUTH_PAGES.includes(pathname)) {
    return NextResponse.redirect(new URL("/", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|voice|_next/static|_next/image|favicon.ico|.*\\..*).*)"],
};
