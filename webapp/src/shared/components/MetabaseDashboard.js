// Copyright (c) 2026 the OMERO.biomero contributors.
// Licensed under the GNU Affero General Public License v3.0 or later; see the
// LICENSE file in the repository root.

import React, { useEffect, useRef, useState } from "react";
import { Button, Callout } from "@blueprintjs/core";
import useDashboard from "../useDashboard";

const rootAttribute = name => document.getElementById("root")?.getAttribute(name);

/** Whether the server serves the Metabase embeds (the opt-in backup) instead of the native pages. */
export const metabaseModeEnabled = () => rootAttribute("data-status-dashboard") === "metabase";

// Metabase behind a reverse proxy can generate absolute localhost URLs; links
// inside the embed open in the OMERO page, rewritten to the current public origin.
const openLinksInPage = event => {
  const anchor = event.target.closest("a");
  if (!anchor?.href) return;
  try {
    const url = new URL(anchor.href);
    if (["localhost", "127.0.0.1"].includes(url.hostname)) {
      window.top.location.href = window.location.origin + url.pathname + url.search + url.hash;
      event.preventDefault();
    } else if (url.hostname === window.location.hostname) {
      window.top.location.href = anchor.href;
      event.preventDefault();
    }
  } catch (_) {
    // ignore invalid URLs
  }
};

/**
 * The Metabase embed of one dashboard, with its token renewal and the admin
 * link to the Metabase interface.
 *
 * @param {string} tokenAttribute - root attribute holding the embed token
 * @param {string} endpoint - URL that renews the token
 * @param {boolean} titled - whether Metabase draws its own dashboard title
 */
export default function MetabaseDashboard({ tokenAttribute, endpoint, active, titled }) {
  const iframeRef = useRef(null);
  const [failed, setFailed] = useState(false);
  const metabaseUrl = rootAttribute("data-metabase-url");
  const isAdmin = rootAttribute("data-is-admin") === "true";
  const { iframeUrl, error, retry } = useDashboard(
    `${metabaseUrl}/embed/dashboard/${rootAttribute(tokenAttribute)}#bordered=true&titled=${titled}&refresh=20`,
    endpoint, active,
  );

  useEffect(() => {
    const iframe = iframeRef.current;
    if (!iframe) return undefined;
    const onLoad = () => {
      try {
        iframe.contentWindow.document.addEventListener("click", openLinksInPage);
      } catch (err) {
        console.warn("Could not attach click handler to iframe:", err);
      }
    };
    iframe.addEventListener("load", onLoad);
    return () => iframe.removeEventListener("load", onLoad);
  }, [iframeUrl, failed]);

  return (
    <div className="p-4">
      {error && <Callout intent="warning" role="alert">
        <p>{error}</p>
        <Button icon="refresh" onClick={retry}>Retry monitor</Button>
      </Callout>}
      {!failed ? (
        <iframe title="Metabase dashboard" src={iframeUrl} className="w-full h-[800px]" frameBorder="0"
          ref={iframeRef} onError={() => setFailed(true)} />
      ) : (
        <div className="error">Error loading Metabase dashboard. Please try refreshing the page.</div>
      )}
      {isAdmin && (
        <div className="mt-4 p-4 bg-blue-50 border border-blue-200 rounded">
          <a href={metabaseUrl} target="_blank" rel="noopener noreferrer" className="text-blue-600 hover:text-blue-800">
            Click here to access the Metabase interface
          </a>
        </div>
      )}
    </div>
  );
}
