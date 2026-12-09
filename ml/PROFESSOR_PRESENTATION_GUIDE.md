# Presenting GitHub Project Health to your professor

**Main finding.** Adding contributor and reviewer concentration changed the models' rankings. Both models correctly classified 183 of 200 repositories at the chosen threshold. With four observed neglect cases in the scored cohort, the experiment supports a reproducible prototype and leaves the research question open.

## Slide 1 — The research question

**Put on the slide.** Can contributor and reviewer concentration help predict future maintenance neglect in public Python repositories?

**Say.** “A project can depend on one maintainer and still respond quickly. We asked whether knowing how concentrated the work was helped predict which repositories would leave later issues and pull requests unattended.”

## Slide 2 — How we measured neglect

**Put on the slide.** Draw a timeline with **Nov 2023–Oct 2024** for features, **Nov 1, 2024** as the cutoff, and **Nov 2024–Jun 2025** for outcomes. Mark **Nov 2024–Mar 2025** as the window when eligible requests opened, leaving 90 days for follow-up.

**Say.** “We called a human-opened request neglected if no other human responded within 30 days and the request was still open and unmerged on day 90. A repository needed at least five eligible requests. We labeled it positive when at least 70% were neglected.”

**If asked about the database.** Supabase stores a versioned 80% label. The ML export applies 70% to the same request counts. This comparison uses the 70% export throughout. [Study definitions](../docs/metrics_plan.md)

## Slide 3 — What the three models use

| Model | Show on the slide |
|---|---|
| Dummy reference | Gives every repository the same score within a fold. |
| Model A | Logistic regression using age, commit count, contributor count, commit recency, open issues, and the share of issues unanswered after 30 days. |
| Model B | The same regression and six features, plus five measures of contribution concentration, reviewer concentration, and contributor retention. |

**Say.** “Model B adds information about who does the work. For example, BF80 is the smallest number of contributors who account for 80% of qualifying commits. We held the learning method constant so the comparison tests the added features as a group. I also built the preprocessing so medians for missing values and scaling came from training rows only.”

## Slide 4 — Which repositories were scored

**Put on the slide.** Use two groups. Label the **200 original repositories, including 4 positives**, as development training and scoring. Label the **50 repositories selected for high neglect** as training only.

**Say.** “We split the original cohort into four folds. For each fold, the models learned from the other three folds and the 50 enrichment repositories. Then they scored the original repositories held out in that fold. Every original repository was scored once per model. The enrichment set helped training, but its selection would make it unsuitable for estimating how often neglect occurs or how well the model works in a new sample.”

## Slide 5 — Development results

| Metric | Dummy | Model A | Model B |
|---|---:|---:|---:|
| Accuracy | 98.0% | 91.5% | 91.5% |
| Neglect cases found | 0 of 4 | 3 of 4 | 3 of 4 |
| False alerts | 0 | 16 | 16 |
| Average precision | 0.020 | 0.198 | 0.181 |
| ROC AUC | 0.500 | 0.940 | 0.943 |

**Say.** “The dummy was accurate because most repositories were negative. It missed all the neglected repositories. A and B each caught three cases, but only three of their 19 alerts were correct. They disagreed on six classifications and each got three of those six right, so the same accuracy came from different predictions.”

Accuracy and alert counts use the fixed **0.50 model-score threshold**. Average precision and ROC AUC summarize the rankings across score thresholds. The four held-out positive cases make both ranking metrics sensitive to individual repositories. [Full results](RESULTS.md)

## Slide 6 — What we can conclude

**Put on the slide.** “Concentration changed the rankings. We need a fresh cohort to determine whether it improves prediction.”

**Say.** “A had higher average precision and B had slightly higher ROC AUC. One positive changes recall by 25 percentage points, so I wouldn’t declare a winner. My part was building the reproducible models, checking that the training and scoring were separated by repo, and preparing saved pipelines and outputs that our evaluation teammate can use on an independent sample.”

**Optional demo.** If GitHub access is available, run `ml.health` from the project folder. Point out the observation dates and the counts behind **Health status**. The status describes request handling that already happened. Optional model scores estimate neglect for a later outcome window. If the API is rate-limited, use the results table. [Command and setup](REPO_HEALTH.md)

## Questions to prepare for

- **Why didn’t you pick the model with the highest accuracy?** With 196 negatives and only four positives, accuracy rewards the dummy for raising zero alerts. The alert counts and average precision help explain model behavior when positives are rare.
- **Does a high score mean the repo has that probability of neglect?** The score ranks repositories. The training mix intentionally contains extra positives, so we have no basis for treating the output as a calibrated probability.
- **How would you answer the research question more confidently?** Choose fresh repository IDs without checking their neglect status or model scores, use the same outcome rule, and compare A and B on the same independent repositories with enough positive cases to quantify uncertainty.
