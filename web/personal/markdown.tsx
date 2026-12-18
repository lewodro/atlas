import { memo, useState, type ComponentPropsWithoutRef } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { Check, Copy, Download } from "lucide-react";
function Code(props: ComponentPropsWithoutRef<"code">) {
  const [copied, setCopied] = useState(false);
  const { children, className, ...rest } = props;
  const text = String(children).replace(/\n$/, "");
  const block = className?.startsWith("language-") || text.includes("\n");
  if (!block)
    return (
      <code className={className} {...rest}>
        {children}
      </code>
    );
  return (
    <span className="code-block">
      <span className="code-toolbar">
        <span>{className?.replace("language-", "") || "code"}</span>
        <button
          aria-label="Copy code"
          onClick={() => {
            void navigator.clipboard.writeText(text).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1800);
            });
          }}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}{" "}
          {copied ? "Copied" : "Copy"}
        </button>
        <button
          aria-label="Download code"
          onClick={() => {
            const a = document.createElement("a");
            a.href = URL.createObjectURL(
              new Blob([text], { type: "text/plain" }),
            );
            a.download = "atlas-code.txt";
            a.click();
            setTimeout(() => URL.revokeObjectURL(a.href), 500);
          }}
        >
          <Download size={14} />
        </button>
      </span>
      <code className={className} {...rest}>
        {children}
      </code>
    </span>
  );
}
export const RichText = memo(function RichText({ text }: { text: string }) {
  return (
    <div className="prose">
      <Markdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[[rehypeKatex, { trust: false, strict: "warn" }]]}
        components={{
          code: Code,
          a: ({ children, ...p }) => (
            <a {...p} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
          img: ({ alt, src }) => (
            <a href={src} target="_blank" rel="noopener noreferrer">
              Image: {alt || "Open external image"}
            </a>
          ),
          table: ({ children, ...p }) => (
            <div className="table-scroll" tabIndex={0}>
              <table {...p}>{children}</table>
            </div>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
});
