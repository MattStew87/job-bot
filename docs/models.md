# Model decisions

For signed-in ranking and supported answers, see [guided mode](guided.md). The optional paid provider below is disabled during guided operation.

## Legacy advisory mode

Use local rules first. A caller can request an optional draft when those rules leave an application answer, qualification question or inbox match unresolved. Select relevant, current excerpts and omit credentials, verification codes and unrelated records.

## Review a specific item

| In Applications | Owner action | What can change |
| --- | --- | --- |
| Needs answer | Select an opening and choose **Review supporting evidence** under a written question. | A cited draft appears under that opening. Use and edit it, then choose the intended scope before saving an answer. |
| Check fit | Open a role with unresolved requirements and choose **Review with selected evidence**. | A suggestion can highlight missing facts. Only a profile update, posting correction or explicit requirement confirmation supplies new evidence. |
| Inbox | Expand a message needing review and choose **Review with selected evidence**. | A suggestion can explain a possible match. The owner decides whether to link or dismiss the message. |

Read the question and check each excerpt before selecting it. Names, company details and other personal information may remain in the text. Mail previews omit email addresses, web links and long phone numbers and flag shortened messages. Review the original before making a decision.

**Prepare for Dot** and **Prepare for Codex** create a private text handoff in the current tab. The owner chooses whether to share it. **Request paid draft** and **Request paid review** send selected material to the configured provider. They require a configured purpose and separate live permission. Changing the selection clears the handoff. A changed record invalidates its preview. A draft or interpretation cannot grant permission, mark an application complete or send a message.

## Developer interface

`decide(store, purpose, evidence, question=...)` takes a purpose of `answer_draft`, `qualification` or `inbox`. Pass evidence as a list of objects with `id` and `text`. A suggestion contains `text` and `citations`, which are evidence IDs from that item. `None` means the normal workflow should continue without a model suggestion. Verify the draft against the citations, since an ID alone cannot prove that a claim is supported. Suggestions never approve evidence, grant permission, determine eligibility or authorize an effect.

`decide_batch(store, purpose, items)` accepts up to four objects with `question` and `evidence`. Group only items that can share a request. It returns one suggestion or abstention per item in input order. Each item has its own citation scope. The complete batch must fit within 8 KiB of JSON. A caller can pass a cooperative `cancelled` callback or set `cache=False` for a fresh decision. A validated live response can be reused for an identical request for one hour. The local cache stores suggestions in the private database.

## Access and authentication

- Deterministic execution is the default. A fixture provider passed through `provider=` supports offline tests. It cannot use the built-in live client.
- `build_handoff("dot", ...)` and `build_handoff("codex", ...)` return bounded advisory requests to pass to the signed-in task. Use the local Dot workflow for access to Job Bot. Codex supports ChatGPT sign-in and API-key sign-in with separate billing. Job Bot does not call private task APIs or read either product's credentials. [Dot setup](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot) · [Codex authentication](https://learn.chatgpt.com/docs/auth)
- The optional OpenAI client uses the Responses API without tools, history or stored responses. The project owner must authorize model access, save a compatible model and explicit prices for the purpose, and connect an API key in the Windows-protected `openai` vault entry as `api_key`. The store must be neither paused nor restored. [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create.md) · [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)

## Settings and accounting

The owner-only commands `model_settings`, `set_model_settings` and `model_usage` inspect or configure the module. Setting a model and prices does not purchase credits, change the permission flag or set up billing. Configure `set_model_settings` with `purpose` and `config`. The required fields are `model`, `input_microusd_per_million`, `output_microusd_per_million` and `daily_budget_microusd`. The optional price fields are `cached_microusd_per_million` and `cache_write_microusd_per_million`. One dollar is one million microdollars. Pass a null config to remove the assignment.

Each live attempt reserves an estimated maximum against its purpose's UTC daily budget in SQLite. Reservation prices the serialized request bytes plus a protocol allowance as input tokens, and uses the request's output token limit. Successful and unsuccessful attempts record provider usage when available. Costs use configured prices. Without cache prices, the estimate uses the ordinary input rate for reads and 1.25 times that rate for writes. Review actual charges in the provider's billing dashboard. If counted tokens exceed an allowance or the provider reports an unexpected service tier, the attempt is recorded and further live attempts for that purpose stop for the UTC day. [Prompt caching rates](https://developers.openai.com/api/docs/guides/prompt-caching.md#cache-lifetime)

If the attempt has no input or output token count, its cost stays unknown and its reservation counts against the budget for that day. Job Bot discards its suggestion and does not retry it. A transient failure with reported usage can retry once, subject to a fresh budget and permission check. A pending attempt left by a process exit retains its reservation. Cancellation stops work at request boundaries and discards a result that arrives after cancellation. A synchronous request can still incur charges while in flight. The Responses API supports remote cancellation for background requests only. [Cancel a response](https://developers.openai.com/api/reference/resources/responses/methods/cancel)
