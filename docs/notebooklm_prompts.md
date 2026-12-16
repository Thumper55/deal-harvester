# NotebookLM prompt templates

Add the Drive folder docs as sources (`Active Supermarket Deals` and the six `Recipe Library` docs), then paste one of these prompts.
Household: 2 adults (one eats ~10% more and snacks heavily), no allergies, £150/week, Tesco primary.
Kitchen: two-drawer air fryer, oven, hob, microwave, slow cooker, food processor.

## 1. Weekly meal plan from current deals
> Using ONLY the deals in "Active Supermarket Deals" and recipes in the Recipe Library docs, build a 7-day dinner plan for 2 adults (male portions ~10% bigger). Prefer Tesco and Clubcard deals. Include at least one easy fish meal if a fish deal is listed. Use the air fryer for quick midweek meals and the slow cooker for batch cooking. For each dinner give the recipe source, the deals it uses and an approximate cost. Flag anything not covered by a deal.

## 2. £150 shopping list
> From the 7-day plan, produce a consolidated shopping list grouped by store (Tesco first). Show quantity, deal price, and a running total. Keep the total at or under £150 including snacks and breakfast/lunch basics. If over, suggest swaps and tell me what to drop first.

## 3. Best-value picks and stock-up advice
> Which 5 deals in the doc are the best value this week and why (unit price, % off, Clubcard/Nectar)? Which are worth stocking up on (freezable or long shelf-life), and which should I skip?

## 4. Use-it-up recipes
> I have these items: <list>. Using the Recipe Library, suggest 3 recipes and note which current deals would fill any gaps.

## 5. Snack and lunch box ideas
> Suggest high-protein snacks and packed lunches for a heavy snacker using this week's deals. Keep each under £1.50 per serving.

## 6. Recipe library search
> From the Recipe Library, list recipes that use an air fryer and take under 30 minutes. Group them by category.

## Tips
- Re-sync the sources in NotebookLM after each workflow run (Wed and Sun) so it sees the new doc text.
- Treat prices as a snapshot: check the linked page before buying.
