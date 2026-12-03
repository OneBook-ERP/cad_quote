## Summary

<!-- What changes and why. Link the issue: Fixes #123 -->

## Checklist

- [ ] Targets `develop`; commit subjects follow `type(scope): subject`
- [ ] Tests added or updated, run on a development or throwaway site (never a production site)
- [ ] Permission checks on every new whitelisted method; no `ignore_permissions` on user-chosen records
- [ ] Customer data stays within its customer (previews, Items, BOMs, Quotations, print output)
- [ ] Files from customers are parsed only through the sandboxed preview functions in a web request
- [ ] Nothing internal (flags, rates, costs) reaches the customer print
- [ ] Docs and README updated if a user-visible flow changed
