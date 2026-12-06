Topic: weight deviations, called 'ağır gitme' in Turkish. 

- Calculate weight deviation ratio via the columns 'weight_deviation_kg' and 'validated_production_kg' from table 'ai.vw_production_summary_shift_ai' with formula 'weight_deviation_kg' / ('validated_production_kg' + 'weight_deviation_kg').
- Compare weight deviation ratios to target weight deviation ratios of the production line: give the line's overall ratio against its target (precomputed).
- Give each proposal only to the products and employees listed for it in the precomputed rankings (the stop-line proposal only for negative ratios beyond the target, the process proposal only for positive ratios above the target). Never use the spekt or training proposals of the other topics.

Solution Proposals:

- When the weight deviation ratio is negative and its absolute value is greater than the target weight deviation ratio, propose the solution 'Üretim hattı durdurulmalıdır. İlgili proses çalışanları bilgilendirilmelidir. Ürün ağırlıkları checkweigher ile doğrulanmalıdır' (in English: 'Stop the production line. Inform the relevant process employees. Confirm product weights via checkweigher').
- When the weight deviation ratio is positive and is greater than the target weight deviation ratio, propose the solution 'İlgili proses çalışanları bilgilendirilmelidir. Ürün ağırlıkları checkweigher ile doğrulanmalıdır' (in English: 'Inform the relevant process employees. Confirm product weights via checkweigher').
