# Studio native RVC provenance

Studio's RVC runtime is a native package: it does not clone, import, or execute an Applio
checkout. Neural-network, pitch, training, and realtime building blocks in the `configs`,
`infer`, `lib`, `realtime`, and `train` packages were initially derived from Applio commit
`92af1f4a4e4cb2735cb2e32862924cb9d7d61b75` and the Retrieval-based Voice Conversion
project, then namespaced and integrated with Studio's storage, security, jobs, batching,
model cache, and streaming lifecycle.

Applio is distributed under the MIT License, copyright © 2026 AI Hispano.
Retrieval-based Voice Conversion WebUI is distributed under the MIT License, copyright
© 2023 liujing04, 源文雨, Ftps, and contributors.

The MIT License permits use, modification, distribution, sublicensing, and sale provided
the copyright and permission notice are retained. The complete notices are also included
in the repository-level `THIRD_PARTY_NOTICES.md`.

## MIT License

Copyright (c) 2026 AI Hispano

Copyright (c) 2023 liujing04, 源文雨, Ftps, and contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this
software and associated documentation files (the "Software"), to deal in the Software
without restriction, including without limitation the rights to use, copy, modify,
merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE
FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
