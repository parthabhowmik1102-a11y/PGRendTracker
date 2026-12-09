# Build plan — PG Rent and Deposit Tracker

## Requirements from the brief

- Provide a user-friendly Python interface and a functional live demo.
- Track each PG student, monthly rent, due date, deposit, payment record, and pending amount.
- Summarize monthly collection and student-wise dues.
- Generate a PDF payment receipt that can be downloaded and printed.
- Support sharing by email and WhatsApp.
- Calculate deposit deductions and estimated move-out refund.

## Implementation plan

1. Use Streamlit for the web interface and SQLite for persistent local records.
2. Keep student, payment, and deduction records linked by student ID so each student's history is available.
3. Calculate monthly paid and pending amounts from payment records; show totals, a per-student table, and a collection chart.
4. Generate a printable PDF receipt for each payment and retain a local receipt copy.
5. Send receipts through configurable SMTP email. For WhatsApp, open a prepared chat and have the operator attach the downloaded PDF; automatic attachment/sending requires WhatsApp Business API setup.
6. Track itemized move-out deductions and display the estimated remaining deposit.
7. Provide setup instructions and a short demonstration sequence.

## Current project choices

- Late fees are not automatically applied until a rate/rule is provided.
- The app is for a local single operator. Local database files should be backed up.
- WhatsApp sharing is user-assisted so that the user confirms and sends the actual attachment.
