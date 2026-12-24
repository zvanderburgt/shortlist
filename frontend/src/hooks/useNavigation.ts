import { useLayoutEffect, useRef, useState } from "react";

export type Navigate = (path: string, replace?: boolean) => void;

const legacyRoutes = new Map([
  ["jobs", "shortlist"],
  ["profile", "experience"],
  ["sources", "settings"],
  ["ops", "usage"],
]);

function current() {
  return window.location.pathname + window.location.hash;
}

export function useNavigation() {
  const [path, setPath] = useState(current);
  const last = useRef<Record<string, string>>({});
  const positions = useRef(new Map<string, { path: string; y: number }>());
  const heading = useRef<HTMLHeadingElement>(null);

  useLayoutEffect(() => {
    const previous = history.scrollRestoration;
    history.scrollRestoration = "manual";
    function restore() {
      // Replace legacy bookmarks in place so Back skips the obsolete URL.
      const url = new URL(window.location.href);
      const [, root, ...rest] = url.pathname.split("/");
      const slug = legacyRoutes.get(root);
      if (slug) {
        if (root === "profile" && rest[0] === "experience") rest[0] = "skills";
        url.pathname = "/" + [slug, ...rest].join("/");
        history.replaceState(history.state, "", url);
      }
      setPath(current());
    }
    restore();
    window.addEventListener("popstate", restore);
    return () => {
      history.scrollRestoration = previous;
      window.removeEventListener("popstate", restore);
    };
  }, []);

  const base = path.split("#")[0];
  useLayoutEffect(() => {
    if (!heading.current) return;
    const switcher = document.activeElement?.closest(".section-switch, .steps");
    if (switcher && !switcher.closest("[hidden]")) return;
    heading.current.focus({ preventScroll: true });
    // A digest shortcut can open a different set of results at the same route.
    const saved = positions.current.get(base);
    window.scrollTo(0, saved?.path === path ? saved.y : 0);
  }, [base]);

  useLayoutEffect(() => {
    if (path === "/") return;
    const root = base.split("/")[1];
    last.current[root] = path;
    if (base === "/shortlist") last.current.discovery = path;
    const remember = () =>
      positions.current.set(base, { path, y: window.scrollY });
    window.addEventListener("scroll", remember);
    return () => window.removeEventListener("scroll", remember);
  }, [path]);

  const navigate: Navigate = (to, replace = false) => {
    // A completed request must not redirect someone who already left the view.
    if (to === current() || path !== current()) return;
    if (replace) history.replaceState(null, "", to);
    else history.pushState(null, "", to);
    setPath(to);
  };
  function reset() {
    last.current = {};
    positions.current.clear();
    history.replaceState(null, "", "/");
    setPath("/");
  }
  return { path, base, last: last.current, heading, navigate, reset };
}
