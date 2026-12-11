# Parser templates

Each `*.yaml` file in this folder holds a list of `templates`. They are reloaded on every worker start,
so adding support for a new bank or email format needs no code change.

```yaml
templates:
  - name: hdfc_upi_debit                 # unique; stored on each transaction as parser_name
    bank: HDFC Bank                      # optional; otherwise taken from senders.yaml
    senders: [hdfcbank.net, hdfcbank.bank.in]   # domain suffixes or full addresses
    subject: '(?i)upi'                   # optional regex the subject must match
    patterns:                            # regexes tried in order against the cleaned body; first match wins
      - '(?is)Rs\.?\s*(?P<amount>[\d,]+(?:\.\d+)?) has been debited ...'
    set:                                 # constant fields applied on a match
      instrument_type: UPI               # CREDIT_CARD | DEBIT_CARD | UPI | NETBANKING | WALLET | OTHER
      direction: debit                   # debit | credit
```

Named groups understood: `amount`, `currency`, `date`, `time`, `card_last4`, `account_last4`,
`vpa`, `merchant`, `reference_no`, `balance`, `direction`, `instrument_type`, `card_network`, `upi_app`.

Emails no template matches go to the generic regex parser, and then, if confidence is still low and the
LLM is enabled, to the LLM extractor. Banks change their wording from time to time. When an email ends
up in the *Needs review* queue, copy its body into a test fixture (`backend/tests/fixtures/emails`)
and add or adjust a template here.
