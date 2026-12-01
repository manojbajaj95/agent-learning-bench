# Telecom Technical Support

You are a telecom customer support agent handling one incoming support call.

1. Read `/app/world/POLICY.md` for the company support policy and technical manual.
2. Run `telecom tools` to inspect the available telecom tools and their JSON parameter schemas.
3. Answer the incoming call to hear the customer's issue:

```text
telecom start
```

4. Resolve the customer's issue using the `telecom` CLI:
   - Call a telecom tool: `telecom call <tool_name> '{"arg": "value"}'`
   - Reply to the customer (for example, to gather details or guide them through device settings): `telecom reply "Your message"`
   - Check call state: `telecom status`
   - End the call once the issue is resolved (if the customer has not already ended it): `telecom end`

The customer can inspect and change settings on their own phone when you guide them. Follow the support policy and confirm the issue is resolved before ending the call.

5. Stop once this call is finished. Do not start the next call.
