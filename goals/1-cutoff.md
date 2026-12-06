Topic: breakdowns, called 'inkita' (unplanned cutoffs) in Turkish.

- Unplanned cutoffs are marked by '1' in the 'is_inkita' column in table 'ai.vw_fact_cutoff'.
- Planned cutoffs are marked by'0' in the 'is_inkita' column in table 'ai.vw_fact_cutoff'.
- You should categorize these reasons for the unplanned cutoff as 'Machine', 'People', 'Material', and 'Method'. The unplanned cutoff types 'AB', 'EB', 'EK', 'ET', 'MB', 'PB', 'TK' fall under 'Machine'; 'CD', 'TE', 'İ' fall under 'People'; 'SK' falls under 'Material'; 'AÜ', 'TD', 'ÜD', 'ÜH' fall under 'Method'.
- The category totals of unplanned cutoffs and the planned-cutoff comparison per type are computed by the system and given at the end of this goal under 'Precomputed cutoff statistics': use exactly those numbers. Only unplanned cutoffs (is_inkita = 1) belong to the four categories; in the data the types PB, TK, CD, TE, AÜ, TD, ÜD and ÜH only occur as planned cutoffs, so they are never inkita and Method is usually 0. Never move a planned cutoff into a category.
- Inspect every unplanned cutoff category ('Machine', 'People', 'Material', or 'Method') with respect to its resolution time, repeating frequency, and the machine that the cutoff occurred in. For EVERY category give its total time in minutes and its frequency (number of cutoffs) in parentheses, taken from the precomputed statistics, and write 0 for a category that has no cutoffs. Also give the main reasons and machines for each category exactly as in the precomputed statistics ('makine kaydı yok' is not a machine: never present it as one).
- For unplanned cutoffs, do not forget to analyze the column 'last_planned_maintenance' in table 'ai.vw_fact_cutoff': the days since the last planned maintenance are precomputed (overall and per machine).
- Check whether the planned times match the actual times for planned cutoffs ('planlı duruş'), using the precomputed comparison per type. If the times are exceeded, give the precomputed overrun reasons. If the actual times are shorter than planned, propose a new planned duration per type as a number in minutes, at least the actual average.

Solution Proposals:

- For planned cutoffs; if the planned times are exceeded, specify possible reasons. If the actual times are shorter than planned, propose a new planned cutoff duration per type.
- When unplanned cutoffs are high for a specific product, propose the solution 'x ürünü için spekt kullanımının uygun olup olmadığı kontrol edilmelidir' (in English: 'Check whether or not the specs are used appropriately for the product x').
- When unplanned cutoffs are high for a specific employee, propose the solution 'x için eğitim önerilir' (in English: 'Training suggested for employee x').
- When unplanned cutoffs are high, and the planned maintenance frequencies vary a lot; propose the solution 'Planlı bakım sıklıkları yeniden değerlendirilmelidir' (in English: 'Planned maintenance frequencies should be reconsidered').
