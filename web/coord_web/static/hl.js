// highlight.js 11.12.0 core with the languages the chat needs, exposed as window.hljs for render.js.
// HCL/Terraform is not among highlight.js's own languages; a small grammar for it is defined here.
import hljs from "/static/vendor/highlight-11.12.0/core.min.js";
import bash from "/static/vendor/highlight-11.12.0/languages/bash.min.js";
import diff from "/static/vendor/highlight-11.12.0/languages/diff.min.js";
import go from "/static/vendor/highlight-11.12.0/languages/go.min.js";
import javascript from "/static/vendor/highlight-11.12.0/languages/javascript.min.js";
import json from "/static/vendor/highlight-11.12.0/languages/json.min.js";
import markdown from "/static/vendor/highlight-11.12.0/languages/markdown.min.js";
import python from "/static/vendor/highlight-11.12.0/languages/python.min.js";
import typescript from "/static/vendor/highlight-11.12.0/languages/typescript.min.js";
import yaml from "/static/vendor/highlight-11.12.0/languages/yaml.min.js";

function hcl(h) {
  const interp = { className: "subst", begin: /\$\{/, end: /\}/ };
  return {
    name: "HCL",
    aliases: ["terraform", "tf", "tfvars"],
    keywords: {
      keyword: "resource data variable output locals module provider terraform moved import check for in if else endif endfor",
      literal: "true false null",
    },
    contains: [
      h.HASH_COMMENT_MODE,
      h.C_LINE_COMMENT_MODE,
      h.C_BLOCK_COMMENT_MODE,
      { className: "string", begin: /<<-?\s*([A-Z_]+)\s*$/, end: /^\s*[A-Z_]+\s*$/m, contains: [interp] },
      { className: "string", begin: /"/, end: /"/, contains: [h.BACKSLASH_ESCAPE, interp] },
      h.NUMBER_MODE,
      { className: "attr", begin: /\b[A-Za-z_][\w-]*(?=\s*=(?!=))/ },
      { className: "title", begin: /\b[a-z_][\w-]*(?=\s*\()/ },
    ],
  };
}

for (const [name, lang, aliases] of [
  ["bash", bash, ["sh", "shell", "zsh", "console"]],
  ["diff", diff, ["patch"]],
  ["go", go, ["golang"]],
  ["javascript", javascript, ["js", "jsx", "mjs"]],
  ["json", json, ["jsonl"]],
  ["markdown", markdown, ["md"]],
  ["python", python, ["py"]],
  ["typescript", typescript, ["ts", "tsx"]],
  ["yaml", yaml, ["yml"]],
  ["hcl", hcl, []],
]) {
  hljs.registerLanguage(name, lang);
  if (aliases.length) hljs.registerAliases(aliases, { languageName: name });
}
window.hljs = hljs;
