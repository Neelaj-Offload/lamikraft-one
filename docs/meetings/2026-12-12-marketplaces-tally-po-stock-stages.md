# Marketplace reports, Tally, purchase orders, three-stage stock

Received from Neelaj Debnath on 2026-12-12. The meeting was held on **2026-12-08, 16:13–16:35 IST** (Wispr Flow, "Marketplace ERP and Stock Management", folder Lamikraft ERP); its full transcript was read on 2026-12-18 and the points the summary left out are in the README under "From the full transcripts". The summary below is the original text, unedited. The English digest for all meetings is in [README.md](README.md).

---

Marketplace ERP ka scope tay hua: Amazon, Flipkart, Pepperfry reports API se, Tally ke liye monthly CSV import, Infinix jaisa PO format, aur board se finished product tak teen-stage stock tracking.

Marketplace Reports

* Amazon, Flipkart, Pepperfry har mahine Excel aur PDF settlement report dete hain, jisme commission, ad jaise deductions headings ke saath hote hain.
   * Example: 300 rupees ka sale, actual mein 150 rupees aaye
* Proposal: developer access/API se dono (Amazon, Flipkart) ka report seedha system mein aaye, stock code wise sale dikhe (jaise CB2).
* Pepperfry ka report abhi API se nahi aata; future mein aaya to uske hisaab se. Sab marketplaces ka format same hai.


Product Code Mapping

* Problem: ek product ka master code (jaise CB02-963) Amazon aur Flipkart par alag ho sakta hai, multiple listings ki wajah se.
* Platform par code delete ya change karne se historical data kharab hoga, isliye ek internal code rakh kar one-time link karna hai.
   * Reference: HR mein ESSL device codes ko HR OS codes se aise hi link kiya tha


Billing aur Tally

* Marketplace per order bill khud banate hain. Unregistered customer ko bill zaroori nahi; registered customer (lagbhag 100 mein 1) ko company bill deti hai.
* Registered customers ka bill Amazon ke bajay system se generate karne ka proposal, Tally ki bill series follow karte hue.
* Tally access abhi read-only hai (Claude/MCP ke through), isliye direct write ya linking possible nahi lagta.
* Workaround: mahine mein ek baar bills filter karke bulk CSV export, phir Tally ke import option se daalna; iske liye ek format chahiye.


Purchase Orders aur Vendor Payments

* Vendor PO ka format Infinix jaisa hoga, lekin thoda alag: photos aur poori description bhi daali jaati hai.
* Invoice payment tracking bhi Infinix jaisa; issue yeh hai ki Crown (LamiKraft ka part) bhi ek tarah se vendor hai.
   * Export (US) billing Crown se, domestic Panel Art se
   * Crown ke PO ka payment Crown hi karega, isliye Crown ka alag tab, total dono ka ek


Stock Management

* Stock teen stage mein: board (Crown se SoneKraft jaata hai), work in progress, aur finished product.
* Crown ke liye SoneKraft customer hai, Panel Art ke liye vendor; kitne board gaye, kitne convert hue aur kitne bache, sab track karna hoga.
* Panel Art ko board cost ke liye Crown ko pay aur invoice karna padega.
* Finished product kai jagah ho sakta hai: office, customer ke paas sample, Ahmedabad, SoneKraft; monitoring mushkil hogi.
* Online ke liye cartons recorded rehte hue block karne hain; koi bhi stock unrecorded nahi jaana chahiye.
* Speaker 1 ka proposal: Unicommerce jaisa sync, ek jagah order par sab marketplaces mein stock ghate; stock 10 se kam par flag, 5 se kam par listing band.
   * Doubt: Amazon stock update (write-back) API third party ko deta hai ya nahi


Baaki Modules

* Margin tracking per order aur total (P&L) dono mein chahiye.
* Payment tracking: kaun sa payment kis step par hai, jaise SoneKraft ko pay karna baaki ya customer se aana baaki.
* Reimbursement module (daily claims, HR wala nahi) aur stock movement ke liye delivery challan, jo exhibitions ke liye sabse important hai.


Agle Kadam

* (Speaker 1) PO ke ek-do sample formats share karna
* (Speaker 2) Tally mein CSV import kaise hoga, internally discuss karke check karna
* (Speaker 2) Check karna ki Amazon API se stock wapas update (sync) ho sakta hai ya nahi
* (Speaker 2) Crown aur Panel Art ka payment structure banana, team aur Raj Ji (Monday) ke saath discuss karke finalize karna
* (Speaker 2) Unrecorded modules hatana, har vyakti ke saath aadha ghanta baith kar ek-ek module poora karna


Liye Gaye Faisle

* Tally se direct linking abhi nahi; baad mein feature ke roop mein dekha jayega
* PO back date mein nahi ban sakta, sirf current date par, Infinix ki tarah
* Credit notes is system mein nahi; zaroorat padi to Tally mein hi banenge
