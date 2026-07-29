# Portable RVC model export

Ready RVC voice profiles can be downloaded from **Voices > Export model** or with:

```http
GET /api/v1/voice-profiles/{profile_id}/export
```

The response is a `.rvc.zip` bundle with this fixed layout:

```text
manifest.json
model/model.pth
index/model.index        # present when the profile has a FAISS index
checksums.sha256
README.txt
```

`manifest.json` identifies the bundle schema, source profile, RVC version, sample rate,
pitch guidance, vocoder, speaker count, portable training metadata, and each payload's
SHA-256 digest and byte size. `checksums.sha256` covers every file except itself. The
response also exposes the complete bundle digest in `X-Studio-Content-SHA256`.

The export does not include reference audio, training recordings, storage URIs, or
server filesystem paths. Export verifies the stored asset digests and safely inspects
the checkpoint and optional index before returning it. A failed integrity or
compatibility check returns HTTP 409 instead of an unverified archive.

To import the model into another Studio workspace, unzip it and upload
`model/model.pth` plus the optional `index/model.index` through **Voices > Import RVC
model**. This preserves the model payloads exactly; the receiving workspace creates its
own content-addressed assets and voice-profile record.
