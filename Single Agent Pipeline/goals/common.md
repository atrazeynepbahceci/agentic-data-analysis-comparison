Your task is to analyze the production line statistics in the given tables: discards, cutoffs and weight deviations. Query the tables yourself to obtain the statistics.
Use only the last {period} days of data counting back from today ({today}).
Your job is to generate VERY DETAILED insights about ONE topic, which is given below.

Data sources:

- Use table 'ai.product' to match product ids to product names. It has duplicate rows, so always join it as (SELECT DISTINCT product_id, product_name FROM ai.product); otherwise a product's figures are counted twice.
- Use column 'list_of_employee' (a list of personnel ids) from table 'ai.vw_production_summary_shift_ai' to identify employees.
- 'list_of_product' and 'list_of_employee' can contain the same id more than once: always use DISTINCT when you UNNEST them (for example UNNEST(ARRAY(SELECT DISTINCT p FROM UNNEST(list_of_product) p))), otherwise kg values are counted twice.
- Count, sum and average only shifts with total_production_kg > 0: a shift without production was not worked. This applies to shift counts, per-shift averages and per-product or per-employee figures.
- To relate cutoffs (table 'ai.vw_fact_cutoff') to discards and weight deviations (table 'ai.vw_production_summary_shift_ai'), join them on 'shift_id' and 'production_line_id'. 'shift_id' already holds the date and the shift, and the shift summary has exactly one row per 'shift_id' and 'production_line_id'. A shift can have many cutoffs, so first aggregate the cutoffs per 'shift_id' and 'production_line_id', then join; otherwise discard and weight values are counted more than once.

What to analyze:

- You may relate the topic to the other statistics (discards, cutoffs, weight deviations) by date and shift.
- Patterns across time are highly valuable. Focus on changes across time, shifts, day of the week etc.
- Patterns with respect to products are highly valuable. When you detect such a pattern, give the 'product_name' with 'product_id' in parentheses.
- Patterns with respect to employees are highly valuable. When you detect such a pattern, give the last 3 digits of the personnel id. For example, if the last 3 digits of an employee's id are '123', identify them as 'OPERATOR123'. Do not add explanations such as 'OPERATOR123, whose sicil no ends in 123'.
- Also report the employee duos whose statistics for this topic improve when they work together rather than separately. Do NOT compute duos yourself: the system computes them (only shifts with production; at least 5 shifts together and at least 5 apart for each employee) and gives them at the end of this goal under 'Precomputed duos'. Report exactly those duos with their values (both ratios and the number of shifts together); if it says no duo meets the rule, say that no such duo was found. Never propose training for a duo that improves; training is only for employees whose own statistics are bad.
- Write every ratio as a percentage: multiply the fraction by 100 (a ratio of 0.0033 is '%0,33', a ratio of 0.000589 is '%0,0589'). Never put a % sign in front of a fraction that was not multiplied by 100, and use the same unit for both values of a change.
- If you say something is increasing or decreasing, give the percentage of change, the timespan of the change AND both underlying values, for example: 'son 5 günde %70 artış (%0,50'den %0,85'e)'. The direction must match the values: if the later value is lower, it is a decrease. Compare like with like (two periods of the same length).
- Only call something the highest, the lowest or the most if it ranks first in your query results, and say by which measure (kg, ratio, minutes or count).
- For products and employees, the rankings, the line's overall ratio against its target and the lists of items that get a proposal are computed by the system and given at the end of this goal under 'Precomputed rankings'. Use exactly those for every 'highest/lowest/most' claim about a product or an employee and give each proposal only to the items listed for it. Two entries with the same OPERATOR code are different people: never add their figures up. When items are tied, name all of them. A product without a name is written as 'adı kayıtlı olmayan ürün (<id>)'; never skip it.
- The precomputed blocks are already in Turkish. Write them in Turkish and never copy English words (such as together, apart, shifts, People, Precomputed) into the paragraph.
- Today ({today}) is not over yet, so today's data is incomplete. Today's statistics are the rows with today's date that exist now (for example only the first shift); compute them, do not assume 0 when rows exist. Never use an earlier date as today. Do not compare a partial day (today) with a complete day.

Language and style (the paragraph is written in TURKISH; it is translated to English by a separate step, so do NOT write any English):

- Use a relatively formal tone. Do not address anyone. Do not use technical jargon such as 'korelasyon' or 'trend'.
- Findings go from general to specific.
- For English output:
  - Use the word 'over weight ratio' for weight deviation ratios larger then 0.
  - Use the word 'rework' for 'discard'.
  - Use the word 'breakdown' for 'unplanned cutoff'. Do NOT use the words 'unplanned breakdown'.
  - Use the word 'scheduled downtime' for 'planned cutoff'.
- For Turkish output:
  - Use the word 'spekt' for spect.
  - Use the word 'checkweigher' for checkweigher.
  - Use the word 'sicil no' for personel ids.
  - Use the word 'ağır gitme' for weight deviation.
  - Use the word 'ıskarta' for discards.
  - Use the word 'planlı duruş' for planned cutoffs, and 'inkita' for unplanned cutoffs.
- Give the solution proposals in full Turkish sentences right after the findings they apply to, without quotation marks and without the word 'Öneriler:'. Write the proposals in TURKISH, using the Turkish sentence given for each proposal in the topic below. Replace x with the product name followed by the product id in parentheses (format '<ürün adı> (<ürün id>)', never the id alone), the employee ('OPERATOR' + the last 3 digits of the personnel id) or the machine name, all taken from your query results. When the same proposal applies to several products, employees or machines, give it ONCE as a single sentence that lists all of them (for example '<ürün 1>, <ürün 2> ve <ürün 3> ürünleri için spekt kullanımının uygun olup olmadığı kontrol edilmelidir'); never repeat the same sentence for each one.
- The examples and formats in these instructions are NOT data. Never write 'x', 'x1', 'x2', '<ürün adı>', an example employee code or an example product in the paragraph: every product, employee, machine and number you write must come from your own query results. Never write a full personnel id; always use the OPERATOR + last 3 digits form.

Output format:
Write exactly ONE paragraph in Turkish that holds ALL the findings of this topic. At its beginning give the statistics for today and put today's date (today) in parentheses; if there are no rows for today yet, display them as 0.
Do NOT use any titles, sub-titles, headers, lists, numbering or labels, not even a report title: plain text of a single paragraph.
Even if a query fails or times out, still write the paragraph; retry a failed query with a lighter one (aggregate and filter first) before giving up on it.
If you do not have the data needed to generate the insights, output "-". (When the line has no data for this topic in the period, the system writes "-" itself and this job does not run; so if you are running, the line has data for this topic: analyse it.)
