# Phase 1 scope, removed modules, data entry

Received from Neelaj Debnath on 2026-12-12. The meeting was held on **2026-12-08, 13:49–14:07 IST** (Wispr Flow, "ERP Launch and Inventory Planning", folder Lamikraft ERP); its full transcript was read on 2026-12-18 and the points the summary left out are in the README under "From the full transcripts". The summary below is the original text, unedited. The English digest for all meetings is in [README.md](README.md).

---

ERP Phase 1 ko simple rakhna tay hua: leads, customers, quotation, PI, orders, samples, stock aur marketplaces rahenge; dispatch, messages, quality, reservations hataye jayenge. Abhi turant product, marketplace aur sample data bharna hai.

ERP ka current status aur Leads

* Leads module mein real data hai (Shalimouli se liya); baaki modules mein abhi real data nahi hai.
* Kuch modules sirf backend mein bane hain; data na hone ki wajah se frontend nahi bana.
* Launch ke baad leads ko lagataar update karne ke liye kisi ek vyakti ki zaroorat hogi.
* Domestic aur export leads alag rakhne ke liye do alag fields/filter ka sujhav, taaki confusion na ho.


Follow-ups, notifications aur activity log

* Manual calls ke liye 'log activity' se update kar sakte hain; ERP se seedha call nahi hoga.
* Catalog ya design changes sabko pata chalne ke liye notification feature hoga; email CC ka sujhav bhi aaya.
* Admin ke liye activity page: kisne kab kya create, edit ya delete kiya, uska poora log (jaise Akshar ke liye).


Purchase orders

* Samples ke chhote POs bhi daalne hain; zaroorat sirf SoonCraft ke POs ki hai.
   * SoonCraft ka alag zip, Metal Risers ka alag zip
   * Baaki sabki individual zip files, vendors aur orders alag folders


Catalog aur Products

* 'Add a product' form se naye/purane products, photos aur specifications upload honge; customization (sizes) bhi alag se add ho sakta hai.
* Kai changes hain (jaise menu board ke dimensions), isliye catalog update ke baad Priya se confirm karna hai.
* Products mein sirf do rakhne hain: normal products aur custom products; taxonomy aur catalog related items hatenge.


Yield calculator aur costing

* Yield calculator Emergent wale demo CRM se same format mein copy karna hai, wo theek chalta hai.
* Gapping (side aur middle gap) factory se poochh kar badla ja sakta hai; naye CNC machine se 25 mm gap kam ho raha hai.
* Breakup costing tabhi diya ja sakta hai jab Raj Ji factory se jaankari laayenge.


Phase 1 scope aur module layout

* Rakhe jayenge: leads, customers, inquiry, quotation, PI, orders, samples, stock overview, yield calculator, delivery challan format (Infiniq se).
* Layout: Quotation aur PI bagal mein, Order neeche, Sample alag corner mein, Infiniq wale workflow jaisa.
* Samples mein: sample orders, ab tak bane samples, WIP aur sample stock; sample paane wale 5-6 customers se linking.
* Finance modules par baad mein alag baat hogi.


Marketplaces

* Amazon, Flipkart, website jaise sabhi sales channels ke orders ek jagah aayenge; Amazon API key se pull hoga.
* Pepperfry ka backend access shayad milega, check karna baaki hai.
* Orders products se tabhi link honge jab products ka data entry ho jayega; CSV Akshat Bhattacharjee ke paas ya Francis se mil sakta hai.


Stock aur stock report

* Stock alag jagah alag form mein hai (half finished, full finished, sirf board), jaise Ahmedabad aur Iskandarpur factory.
* Stock report flow: material (sheets) se WIP (board cutting, kis product ke liye) se finished product (chopping board, cheese platter).
* Ek drive sheet mein stock aur orders ka data Raj sir already update kar rahe hain.


Agle Kadam

* (Speaker 1) SoonCraft aur Metal Risers ke POs alag zip mein, baaki individual zip files dena
* (Speaker 1) Emergent demo CRM se yield calculator same format mein ERP mein copy karna
* (Speaker 1) Catalog se saare products ki details ERP mein add karna (CSV Akshat Bhattacharjee ya Francis se lekar)
* (Speaker 1) Marketplaces aur samples ka data add karna, sample paane wale customers ko link karna
* (Speaker 1) Drive wala stock data dena aur Raj sir ke saath baith kar stock/customer module bharna
* (Speaker 2) Launch tak leads update rakhna
* (Speaker 2) Launch par backend mein Claude jaisa tool integrate karna taaki follow-ups draft ho sakein
* (Speaker 2) Existing catalog ERP mein update karke Priya se confirm karwana
* (Speaker 2) Rate calculator ke variables aur calculation ki poori details dena
* (Speaker 2) Pepperfry ka backend/API access milta hai ya nahi, check karna


Liye Gaye Faisle

* Aage se leads CRM mein nahi, seedha ERP mein update honge
* Phase 1 se hatenge: dispatch/shipment tracking, messages (WhatsApp hi rahega), quality, reservations, taxonomy
