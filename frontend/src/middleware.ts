import { NextRequest, NextResponse } from "next/server";

const PROTECTED_PATHS = ["/submit", "/challenges/new"];
const REVIEWER_PATHS = ["/reviewer"];
const COMPANY_PATHS = ["/company"];

export function middleware(request: NextRequest) {
  const token = request.cookies.get("ma_token")?.value;
  const { pathname } = request.nextUrl;

  // Check if path requires authentication
  const isProtected = PROTECTED_PATHS.some((p) => pathname.startsWith(p));
  const isReviewerPath = REVIEWER_PATHS.some((p) => pathname.startsWith(p));
  const isCompanyPath = COMPANY_PATHS.some((p) => pathname.startsWith(p));

  if ((isProtected || isReviewerPath || isCompanyPath) && !token) {
    const loginUrl = new URL("/login", request.url);
    loginUrl.searchParams.set("redirect", pathname);
    return NextResponse.redirect(loginUrl);
  }

  // For reviewer paths, decode token and check role
  if (isReviewerPath && token) {
    try {
      const payload = JSON.parse(
        Buffer.from(token.split(".")[1], "base64").toString()
      );
      const role = payload.role;
      if (role !== "reviewer" && role !== "admin") {
        return NextResponse.redirect(new URL("/", request.url));
      }
    } catch {
      const loginUrl = new URL("/login", request.url);
      return NextResponse.redirect(loginUrl);
    }
  }

  // For company paths, decode token and check role
  if (isCompanyPath && token) {
    try {
      const payload = JSON.parse(
        Buffer.from(token.split(".")[1], "base64").toString()
      );
      const role = payload.role;
      if (role !== "company") {
        return NextResponse.redirect(new URL("/", request.url));
      }
    } catch {
      const loginUrl = new URL("/login", request.url);
      return NextResponse.redirect(loginUrl);
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/submit/:path*", "/challenges/new", "/reviewer/:path*", "/company/:path*"],
};
