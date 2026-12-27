import { NextResponse, type NextRequest } from "next/server";

// An optimistic check only: the API enforces auth on every request. The CSRF cookie lives as long
// as the refresh session and, unlike the refresh cookie, is visible on every path.
export function proxy(request: NextRequest) {
  const signedIn = request.cookies.has("ns_csrf");
  const { pathname } = request.nextUrl;
  const authPage = pathname === "/sign-in" || pathname === "/sign-up";
  // /invite and /alert are for contacts, who have no account.
  const publicPage = authPage || ["/", "/safety", "/styleguide", "/invite", "/alert"].includes(pathname);
  if (!signedIn && !publicPage) {
    return NextResponse.redirect(new URL(`/sign-in?next=${encodeURIComponent(pathname)}`, request.url));
  }
  if (signedIn && authPage) {
    return NextResponse.redirect(new URL("/dashboard", request.url));
  }
}

export const config = { matcher: ["/((?!api|_next|icon.svg|manifest.webmanifest|opengraph-image).*)"] };
