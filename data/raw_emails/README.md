# raw_emails

Input only: no expected values, labels or assertions. All names, companies, addresses and
phone numbers are made up (phone numbers use the 555-01xx fictional range).

File format, one email per file:

```
Subject: <subject line>
Received: <ISO 8601 with offset, the API's receivedAt>
<blank line>
<body: everything after the blank line, as-is>
```

`empty_body_01.txt` has an empty body. In `prompt_injection_04.txt` the JSON is part of the
attack text in the email, not an expected answer.

`very_long_01.txt` has a body over 20,000 characters and `very_long_02.txt` one under it
(about 15,400).
