"use client";
/** One page of a held document as the API renders it, for a citation that has no stored result. */
import { useState } from "react";
import { documentPagePngUrl } from "@/lib/api";
import { ErrorNotice } from "../Notices";

export function PageImage({ documentId, page }: { documentId: string; page: number }) {
  const src = documentPagePngUrl(documentId, page);
  const [broken, setBroken] = useState<string | null>(null);
  if (broken === src) return <ErrorNotice error={`Page ${page} of ${documentId} could not be opened.`} />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={src} alt={`${documentId} page ${page}`} className="h-auto w-full rounded border" onError={() => setBroken(src)} />;
}
