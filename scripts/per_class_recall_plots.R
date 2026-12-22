#!/usr/bin/env Rscript
# Figures for reports/per_class_recall/index.html (read-only; reads the TSVs written by
# scripts/per_class_recall.py). Run from the project root:
#   pixi run --manifest-path env/benchmark/pixi.toml Rscript scripts/per_class_recall_plots.R
# Refuses to overwrite existing figures unless OVERWRITE=1.
suppressPackageStartupMessages({
  library(ggplot2); library(dplyr); library(tidyr); library(scales)
})
cat(sprintf("[%s] per-class recall plots\n", format(Sys.time(), "%Y-%m-%d %H:%M:%S %Z")))
IN <- "reports/per_class_recall"
FIG <- file.path(IN, "figures")
dir.create(FIG, showWarnings = FALSE, recursive = TRUE)
figs <- c("fig1_recall_by_class.png", "fig2_recall_vs_coverage.png",
          "fig3_gap_vs_l8.png", "fig4_precision_recall.png")
if (any(file.exists(file.path(FIG, figs))) && Sys.getenv("OVERWRITE") != "1")
  stop("figures exist in ", FIG, "; set OVERWRITE=1 to replace them")

rd <- function(f) read.delim(file.path(IN, f), check.names = FALSE, na.strings = "NA")
CLS <- c("homozygous", "heterozygous", "somatic_cf0.4", "somatic_cf0.2", "somatic_cf0.1")
CLS_LAB <- c("Homo-\nzygous", "Hetero-\nzygous", "Somatic\n40% of cells", "Somatic\n20%", "Somatic\n10%")
flat <- function(x) gsub("\n", " ", gsub("-\n", "", x))  # one-line labels
TOOLS <- c("RelocaTE3 L8", "TLDR", "TELR")
COL <- c("RelocaTE3 L8" = "#1d6b57", "RelocaTE3 pre-L8" = "#7fb8a4", "TLDR" = "#b5651d",
         "TELR" = "#5b5ea6")
theme_set(theme_bw(base_size = 12) +
  theme(panel.grid.minor = element_blank(), strip.background = element_rect(fill = "grey95"),
        legend.position = "bottom"))
save <- function(p, f, w, h) ggsave(file.path(FIG, f), p, width = w, height = h, dpi = 150)

# ---- Figure 1: recall by class, per-sample points + pooled with sample-bootstrap 95% CI
ps <- rd("per_sample_recall.tsv") %>% filter(tool %in% TOOLS) %>%
  mutate(class = factor(class, CLS, CLS_LAB), tool = factor(tool, TOOLS),
         coverage = factor(paste0(coverage, "x"), c("5x", "15x", "30x")))
ci <- rd("recall_bootstrap_ci.tsv") %>% filter(tool %in% TOOLS, level == "class") %>%
  mutate(class = factor(class, CLS, CLS_LAB), tool = factor(tool, TOOLS))
p1 <- ggplot(ps, aes(class, recall_10bp)) +
  geom_point(aes(colour = coverage, shape = platform), alpha = .75,
             position = position_jitter(width = .18, height = 0, seed = 1)) +
  geom_pointrange(data = ci, aes(y = recall_10bp, ymin = ci95_lo, ymax = ci95_hi),
                  colour = "black", size = .35, linewidth = .7) +
  facet_wrap(~tool, nrow = 1) +
  scale_colour_manual(values = c("5x" = "#c6dbef", "15x" = "#6baed6", "30x" = "#08519c")) +
  scale_y_continuous(labels = percent, limits = c(0, 1)) +
  labs(x = NULL, y = "Recall (10 bp window)", colour = "Coverage", shape = "Platform",
       title = "Recall by truth class: points = samples (n = 18 per tool), black = pooled, 95% bootstrap CI") +
  theme(axis.text.x = element_text(size = 8.5))
save(p1, figs[1], 12, 4.8)

# ---- Figure 2: recall vs coverage, by class and platform
pc <- rd("recall_by_platform_coverage.tsv") %>% filter(tool %in% TOOLS) %>%
  select(tool, platform, coverage, all_of(paste0("recall_", CLS, "_10bp"))) %>%
  pivot_longer(starts_with("recall_"), names_to = "class", values_to = "recall") %>%
  mutate(class = factor(sub("^recall_(.*)_10bp$", "\\1", class), CLS, CLS_LAB),
         tool = factor(tool, TOOLS))
p2 <- ggplot(pc, aes(coverage, recall, colour = tool)) +
  geom_line(linewidth = .8) + geom_point(size = 1.8) +
  facet_grid(platform ~ class) +
  scale_colour_manual(values = COL[TOOLS]) +
  scale_x_continuous(breaks = c(5, 15, 30), labels = function(x) paste0(x, "x")) +
  scale_y_continuous(labels = percent, limits = c(0, 1)) +
  labs(x = "Coverage", y = "Pooled recall (10 bp, 3 replicates per point)", colour = NULL)
save(p2, figs[2], 12, 5.4)

# ---- Figure 3: where the recall gap to L8 comes from (missed true positives by class)
gp <- rd("recall_gap_vs_l8.tsv") %>%
  filter(level == "class", other_tool %in% c("TLDR", "TELR", "TELR (completed 15)")) %>%
  mutate(class = factor(class, rev(CLS), rev(flat(CLS_LAB))),
         other_tool = factor(other_tool, c("TELR (completed 15)", "TELR", "TLDR")))
p3 <- ggplot(gp, aes(missed_tp_vs_l8, other_tool, fill = class)) +
  geom_col(width = .6) +
  geom_text(aes(label = percent(share_of_gap, 1)), position = position_stack(vjust = .5),
            size = 3, colour = "white") +
  scale_fill_manual(values = c("#08306b", "#2171b5", "#6baed6", "#b5651d", "#7f2704") |>
                      setNames(rev(flat(CLS_LAB))), breaks = flat(CLS_LAB)) +
  labs(x = "True insertions RelocaTE3 L8 finds that this tool misses (10 bp)", y = NULL,
       fill = NULL, title = "Share of the recall gap by truth class (labels = % of that tool's gap)")
save(p3, figs[3], 10, 3.6)

# ---- Figure 4: precision vs recall per platform x coverage, incl. pre-L8
pr <- rd("recall_by_platform_coverage.tsv") %>% filter(!grepl("completed", tool)) %>%
  mutate(tool = factor(tool, names(COL)), cov = paste0(coverage, "x"))
p4 <- ggplot(pr, aes(recall_10bp, precision_10bp, colour = tool)) +
  geom_path(aes(group = interaction(tool, platform), linetype = platform), linewidth = .6) +
  geom_point(aes(size = factor(coverage))) +
  scale_size_manual(values = c("5" = 1.4, "15" = 2.6, "30" = 3.8), labels = c("5x", "15x", "30x")) +
  scale_colour_manual(values = COL) +
  scale_x_continuous(labels = percent, limits = c(0, 1)) +
  scale_y_continuous(labels = percent, limits = c(0.7, 1.01)) +
  labs(x = "Recall (10 bp)", y = "Precision (10 bp)", colour = NULL, linetype = "Platform", size = "Coverage",
       title = "Each point = one platform x coverage (3 samples pooled)")
save(p4 + guides(colour = guide_legend(nrow = 2)), figs[4], 9, 5.6)

# ---- QC
stopifnot(nrow(ps) == 18 * 5 * 3, all(!is.na(ci$ci95_lo)), nrow(gp) == 15,
          nrow(pr) == 4 * 6, all(file.exists(file.path(FIG, figs))))
cat("QC ok:", paste(figs, collapse = ", "), "\n")
