import { expect, it } from "vitest";
import { pathFromAddress } from "./Site";

it.each([
  ["site.example.org/posts/12/", "/posts/12/"],
  ["site.example.org", "/"],
  ["site.example.org?q=a", "/?q=a"],
  ["https://site.example.org/posts/12/?q=a", "/posts/12/?q=a"],
  ["posts/12/", "/posts/12/"],
  ["/site.example.organic/", "/site.example.organic/"],
])("reads %s as %s on the site's own host", (typed, path) => expect(pathFromAddress("site.example.org", typed)).toBe(path));
