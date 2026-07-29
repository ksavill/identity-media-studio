# External review links

Studio can issue a tokenized public link to a persistent, watermarked review proxy.

Link creation selects one asset, a label, expiry, and optional maximum view count. The
proxy is generated once and stored as an ordinary asset:

- images are metadata-stripped JPEGs with a visible watermark;
- video is transcoded to a bounded MP4 with a persistent overlay;
- audio is rendered into a watermarked video proxy.

Opening the page consumes a view and establishes a short-lived page session. The media
endpoint requires that session, returns inline content, and never reveals the source
asset URI.

Links stop working after expiry, view exhaustion, or direct revocation. The stored proxy
may remain for technical lineage and lifecycle management.
