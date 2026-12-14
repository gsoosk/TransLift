# FudanSELab_train-ticket-0002 — systematic problems

Reported by the reviewer of batch FudanSELab_train-ticket-0002 and recorded here by the orchestrator.
txscan at the time: eae7417b5131. Batch outcome: 25/25 valid, 21 confirmed, 4 corrected.

- **Operations on statically unreachable code are counted.** In `e2010b7cc7a1` (InitData.run,
  ts-inside-payment-service) the extractor listed `paymentRepository.save` at
  InsidePaymentServiceImpl.java:364, guarded by `paymentTemp == null` at :362 where `paymentTemp` came
  from `PaymentRepository.findById`, which returns `Optional<Payment>`. Spring Data never returns a null
  Optional, so the branch is dead and the write is phantom; the shape was also wrong
  (startup/multi-write -> startup/single-write). The reviewer judged this a one-off, but it is the third
  instance of the same class across the corpus, after the dead `instanceof WeblogPermission` branch in
  [apache_roller-0004] and the unreachable tag-removal call in MediaFileAdd.save in
  [apache_roller-0007]. The extractor has no notion of a condition that cannot hold, so any operation
  behind one is reported. Worth treating as a known limitation rather than three unrelated findings.
- **The if/else multi-write over-approximation reaches more transactions than calibration listed.**
  `cfea88855ccf` (InsidePaymentController.pay) needed the same correction as the documented
  `e8682bad3610`: its two saves at InsidePaymentServiceImpl.java:115 and :125 are in mutually exclusive
  branches, so the shape is read-then-write, not multi-write. Calibration names the pattern and two
  examples; reviewers should expect it wherever an edit action chooses between create and update.
- **The documented `cascade` over-approximation was confirmed in practice.** `1571e22afae3`
  (FoodDeliveryController.updateDeliveryTime) had `food_delivery_order_food_list` removed from its
  write list at FoodDeliveryServiceImpl.java:167, one of the three sites calibration predicted.
