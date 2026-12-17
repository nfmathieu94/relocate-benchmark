# Shared helpers for the RelocaTE benchmark report. Sourced by make_report.R
# and by tests/smoke_report.R so both share ONE copy of the styling header,
# TSV reader, and small stats helpers.

suppressPackageStartupMessages({
  library(ggplot2)
  library(dplyr)
  library(tidyr)
  library(scales)
  library(patchwork)
})

# ---- lab styling helpers -------------------------------------------------
skill_dir <- "~/.claude/skills/ggplot-figures"
for (f in c("theme_lab.R", "palettes.R", "figure_sizes.R", "save_figure.R")) {
  src <- file.path(skill_dir, "R", f)
  if (file.exists(src)) source(src)
}
if (!exists("theme_lab")) theme_lab <- function(...) theme_gray()
if (!exists("scale_color_lab")) scale_color_lab <- function(...) scale_colour_hue()
if (!exists("scale_fill_lab")) scale_fill_lab <- function(...) scale_fill_hue()

read_tsv <- function(p) read.delim(p, sep = "\t", stringsAsFactors = FALSE, check.names = FALSE)

# Pretty caller labels without hardcoding the set:
#   relocate3-<te>-<genome> -> RelocaTE3-<te>/<genome>
#   relocate2               -> RelocaTE2
# Keys in caller_labels take their explicit label (mirrors CALLER_LABELS in
# pipeline/config_env.py and dashboard/data/loaders.py).
caller_labels <- c("relocate3-longread" = "RelocaTE3 long-read",
                   "relocate3-longread-l8" = "RelocaTE3 long-read L8")
pretty_caller <- function(x) {
  derived <- ifelse(grepl("^relocate3-", x),
         sub("^relocate3-([^-]+)-(.+)$", "RelocaTE3-\\1/\\2", x),
         ifelse(grepl("^relocate", x, ignore.case = TRUE),
                sub("relocate", "RelocaTE", x, ignore.case = TRUE), x))
  ifelse(x %in% names(caller_labels), unname(caller_labels[x]), derived)
}
class_levels <- c("homozygous", "heterozygous", "somatic_insertion")
class_labs <- c(homozygous = "Homozygous", heterozygous = "Heterozygous",
                somatic_insertion = "Somatic")

sem <- function(x) if (length(x) > 1) sd(x) / sqrt(length(x)) else 0

# Common line-with-SEM geom builder.
line_sem <- function(df, y) {
  ggplot(df, aes(coverage, mean, colour = caller, group = caller)) +
    geom_errorbar(aes(ymin = mean - se, ymax = mean + se), width = 1.2,
                  linewidth = 0.4, alpha = 0.8) +
    geom_line(linewidth = 0.9) +
    geom_point(size = 2.1) +
    scale_color_lab() +
    scale_x_continuous(breaks = sort(unique(df$coverage))) +
    labs(colour = NULL)
}

# ---- per-event data loader -----------------------------------------------
# Concatenate every per_sample/<caller>/<sample>/matches.tsv into one tidy
# per-event frame, tagging caller/coverage/replicate parsed from the path.
load_matches <- function(reports_dir = "reports") {
  files <- Sys.glob(file.path(reports_dir, "per_sample", "*", "*", "matches.tsv"))
  if (length(files) == 0) stop("no matches.tsv under ", reports_dir, "/per_sample")
  parts <- lapply(files, function(f) {
    d <- read_tsv(f)
    if (nrow(d) == 0) return(NULL)
    rel    <- strsplit(f, .Platform$file.sep)[[1]]
    caller <- rel[length(rel) - 2]
    sample <- rel[length(rel) - 1]
    cov    <- as.integer(sub(".*cov([0-9]+)x.*", "\\1", sample))
    rep    <- as.integer(sub(".*rep([0-9]+).*", "\\1", sample))
    d$caller <- pretty_caller(caller); d$sample <- sample
    d$coverage <- cov; d$replicate <- rep
    d
  })
  dplyr::bind_rows(parts)
}

load_truth <- function(path = "truth/truth.tsv") read_tsv(path)

# ---- plot builders -------------------------------------------------------
# A1: genotype / detection confusion matrix (row-normalised per truth class).
plot_confusion <- function(matches) {
  df <- matches %>%
    dplyr::mutate(
      truth_class = factor(biological_class, levels = class_levels),
      called = ifelse(matched == 0 | is.na(call_status) | call_status == "",
                      "missed", call_status)) %>%
    dplyr::filter(!is.na(truth_class))
  # Data-driven called-status axis: every status present, "missed" forced last.
  lvls <- c(sort(setdiff(unique(df$called), "missed")), "missed")
  df <- df %>%
    dplyr::mutate(called = factor(called, levels = lvls)) %>%
    dplyr::count(caller, truth_class, called, name = "n", .drop = FALSE) %>%
    dplyr::group_by(caller, truth_class) %>%
    dplyr::mutate(row_frac = if (sum(n) > 0) n / sum(n) else 0) %>% dplyr::ungroup()
  # Readable labels for known statuses; fall back to raw value otherwise.
  status_lab <- c(homozygous = "Hom", heterozygous = "Het",
                  `homozygous/excision_no_footprint` = "Hom-exc",
                  somatic_insertion = "Somatic", missed = "Missed")
  labs_vec <- ifelse(lvls %in% names(status_lab), status_lab[lvls], lvls)
  ggplot(df, aes(called, truth_class, fill = row_frac)) +
    geom_tile(colour = "white", linewidth = 0.5) +
    geom_text(aes(label = sprintf("%d\n%.0f%%", n, 100 * row_frac)), size = 3) +
    facet_wrap(~caller) +
    scale_fill_gradient(low = "#F7FBFF", high = "#08519C", labels = scales::percent,
                        limits = c(0, 1), breaks = c(0, 0.5, 1), name = "Row %",
                        guide = guide_colourbar(barwidth = grid::unit(3.5, "cm"),
                                                barheight = grid::unit(0.4, "cm"))) +
    scale_x_discrete(labels = labs_vec) +
    scale_y_discrete(labels = class_labs) +
    labs(title = "Genotype / detection confusion",
         subtitle = "Row-normalised: where each truth class's events land (pooled over coverage)",
         x = "Called status", y = "Truth class")
}

# A2: breakpoint positional accuracy ECDF (matched events, per coverage).
plot_breakpoint <- function(matches) {
  df <- matches %>%
    dplyr::filter(matched == 1, !is.na(distance_bp)) %>%
    dplyr::mutate(distance_bp = as.numeric(distance_bp),
                  coverage = factor(paste0(coverage, "x"),
                                    levels = paste0(sort(unique(coverage)), "x")))
  ggplot(df, aes(distance_bp, colour = caller)) +
    stat_ecdf(linewidth = 0.9) + facet_wrap(~coverage) +
    scale_color_lab() +
    coord_cartesian(xlim = c(0, 20)) +
    scale_y_continuous(labels = scales::percent) +
    labs(title = "Breakpoint positional accuracy",
         subtitle = "ECDF of |called - true| position for matched events; steeper/left = better",
         x = "Distance to true position (bp)", y = "Cumulative fraction of calls",
         colour = NULL)
}

# A3: per-event caller agreement bar (which caller(s) detected each truth event).
# Filter blank event_id so the "Neither" bucket counts only genuine truth events.
plot_intersection <- function(matches) {
  callers <- sort(unique(matches$caller))
  det <- matches %>%
    dplyr::filter(event_id != "") %>%
    dplyr::group_by(sample, event_id, caller) %>%
    dplyr::summarise(hit = as.integer(any(matched == 1)), .groups = "drop") %>%
    tidyr::pivot_wider(names_from = caller, values_from = hit, values_fill = 0)
  callers <- intersect(callers, names(det))               # only materialized caller columns
  hits  <- as.matrix(det[, callers, drop = FALSE]) == 1   # logical matrix, no char coercion
  n_hit <- rowSums(hits)
  label_row <- function(i) {
    if (n_hit[i] == 0) return("Neither")
    if (n_hit[i] == length(callers)) return("Both")
    paste0(paste(callers[hits[i, ]], collapse = "+"), "-only")
  }
  det$set <- vapply(seq_len(nrow(det)), label_row, character(1))
  df <- det %>% dplyr::count(set, name = "n") %>%
    dplyr::mutate(set = forcats::fct_reorder(set, n))
  ggplot(df, aes(set, n, fill = set)) +
    geom_col(width = 0.7, show.legend = FALSE) +
    geom_text(aes(label = n), hjust = -0.15, size = 3.4) +
    coord_flip() +
    scale_y_continuous(expand = expansion(mult = c(0, 0.12))) +
    labs(title = "Per-event caller agreement",
         subtitle = "Truth events by which caller(s) detected them (pooled over all samples)",
         x = NULL, y = "Truth events")
}

# A4: missed-event profile - detection recall stratified by strand and TSD.
plot_missed_profile <- function(matches) {
  df <- matches %>%
    dplyr::mutate(
      ambiguous_tsd = dplyr::case_when(is.na(tsd) | tsd == "" ~ "Unknown TSD",
                                       grepl("^N+$", tsd) ~ "Ambiguous TSD (N)",
                                       TRUE ~ "Defined TSD"),
      strand = ifelse(strand %in% c("+","-"), strand, "?")) %>%
    tidyr::pivot_longer(c(strand, ambiguous_tsd),
                        names_to = "facet", values_to = "level") %>%
    dplyr::group_by(caller, facet, level) %>%
    dplyr::summarise(recall = mean(matched == 1),
                     n_events = dplyr::n_distinct(event_id), .groups = "drop") %>%
    dplyr::mutate(facet = dplyr::recode(facet, strand = "Strand",
                                        ambiguous_tsd = "TSD definition"))
  # One event-count label per stratum (both callers share the same event set),
  # placed above the taller bar so thin strata like a lone ambiguous-TSD event
  # read as "n=1", not as a missing/blank bar.
  lab <- df %>% dplyr::group_by(facet, level) %>%
    dplyr::summarise(y = max(recall), n_events = max(n_events), .groups = "drop")
  ggplot(df, aes(level, recall, fill = caller)) +
    geom_col(position = position_dodge(0.8), width = 0.7) +
    geom_text(data = lab, aes(level, y, label = paste0("n=", n_events)),
              inherit.aes = FALSE, vjust = -0.6, size = 2.7, colour = "grey30") +
    facet_wrap(~facet, scales = "free_x") +
    scale_fill_lab() +
    scale_y_continuous(limits = c(0, 1.05), labels = scales::percent) +
    labs(title = "What do missed events have in common?",
         subtitle = "Detection recall stratified by strand and TSD ambiguity (pooled); n = distinct truth events",
         x = NULL, y = "Detection recall", fill = NULL)
}

# Canonical per-condition metrics shared by B2 (PR) and B4 (F1) so the two
# figures never disagree on recall/precision for the same caller x coverage x class.
cond_metrics <- function(corr, prec) {
  corr$caller <- pretty_caller(corr$caller); prec$caller <- pretty_caller(prec$caller)
  rec <- corr %>%
    dplyr::group_by(caller, coverage, biological_class) %>%
    dplyr::summarise(recall = sum(as.numeric(detected_events)) /
                              sum(as.numeric(truth_events)), .groups = "drop")
  pr <- prec %>%
    dplyr::group_by(caller, coverage) %>%
    dplyr::summarise(precision = mean(as.numeric(overall_precision), na.rm = TRUE),
                     .groups = "drop")
  rec %>% dplyr::left_join(pr, by = c("caller", "coverage")) %>%
    dplyr::mutate(coverage = as.integer(coverage),
                  biological_class = factor(biological_class, levels = class_levels),
                  f1 = ifelse(precision + recall > 0,
                              2 * precision * recall / (precision + recall), 0))
}

# Numeric-ordered coverage factor so panels/labels read 5x, 15x, 30x (not
# alphabetical 15x, 30x, 5x).
cov_factor <- function(coverage) {
  cov <- as.integer(coverage)
  factor(paste0(cov, "x"), levels = paste0(sort(unique(cov)), "x"))
}

# B1: detection recall vs expected VAF with per-group logistic fit (LOD50).
# Pools hom/het/somatic onto a single expected-VAF axis; fits recall ~ log10(vaf)
# per caller x coverage; the VAF at 50% recall is the limit of detection.
plot_lod <- function(matches) {
  pts <- matches %>%
    dplyr::mutate(vaf = as.numeric(expected_vaf)) %>%
    dplyr::group_by(caller, coverage, vaf) %>%
    dplyr::summarise(recall = mean(matched == 1), n = dplyr::n(), .groups = "drop")
  fit_one <- function(d) {
    d <- d[d$n > 0, ]
    if (dplyr::n_distinct(d$vaf) < 3 || all(d$recall %in% c(0, 1))) return(NULL)
    m <- tryCatch(glm(recall ~ log10(vaf), weights = n, family = binomial, data = d),
                  error = function(e) NULL)
    if (is.null(m)) return(NULL)
    grid <- data.frame(vaf = 10^seq(log10(min(d$vaf)), log10(max(d$vaf)), length.out = 60))
    grid$recall <- predict(m, grid, type = "response")
    grid
  }
  curves <- pts %>% dplyr::group_by(caller, coverage) %>%
    dplyr::group_modify(~ {
      g <- fit_one(.x)
      if (is.null(g)) g <- .x[0, c("vaf", "recall")]
      g
    }) %>% dplyr::ungroup()
  # Same numeric-ordered coverage factor levels on both frames.
  lvls <- paste0(sort(unique(as.integer(pts$coverage))), "x")
  pts$covx    <- factor(paste0(as.integer(pts$coverage), "x"), levels = lvls)
  curves$covx <- factor(paste0(as.integer(curves$coverage), "x"), levels = lvls)
  ggplot(pts, aes(vaf, recall, colour = caller)) +
    geom_line(data = curves, aes(vaf, recall), linewidth = 0.9) +
    geom_point(aes(size = n), alpha = 0.8) +
    facet_wrap(~ covx) +
    scale_color_lab() + scale_size_continuous(guide = "none") +
    scale_x_log10() + scale_y_continuous(limits = c(0, 1), labels = scales::percent) +
    labs(title = "Detection sensitivity vs variant allele frequency",
         subtitle = "Logistic fit per caller; VAF at 50% detection = limit of detection (LOD50)",
         x = "Expected VAF (log scale)", y = "Detection recall", colour = NULL)
}

# B2: precision-recall operating points, one point per caller x coverage x class.
# Recall from correctness (per-class), precision from precision.tsv (per-sample,
# GLOBAL all-calls denominator - a documented caveat surfaced in the subtitle).
plot_pr <- function(corr, prec) {
  df <- cond_metrics(corr, prec) %>%
    dplyr::mutate(covx = cov_factor(coverage))
  ggplot(df, aes(recall, precision, colour = caller, shape = biological_class)) +
    geom_point(size = 3, alpha = 0.9) + facet_wrap(~ covx) +
    scale_color_lab() +
    scale_shape_discrete(labels = class_labs, name = NULL) +
    scale_x_continuous(limits = c(0, 1), labels = scales::percent) +
    scale_y_continuous(limits = c(0, 1), labels = scales::percent) +
    labs(title = "Precision-recall operating points",
         subtitle = "Precision = matched / all calls per sample (global denominator); one point per class",
         colour = NULL)
}

# B3: connected dot plot of per-caller detection recall per coverage x class.
# Caller-agnostic: pivots every "<caller>_detection_recall" column in the
# head-to-head table, so it works for any number of enabled callers. The grey
# connector spans each row's caller range (the head-to-head recall gap when 2).
plot_dumbbell <- function(h2h) {
  df <- h2h %>%
    dplyr::mutate(biological_class = factor(biological_class, levels = class_levels),
                  row = paste0(coverage, "x  ", class_labs[as.character(biological_class)])) %>%
    tidyr::pivot_longer(ends_with("_detection_recall"),
                        names_to = "caller", values_to = "recall") %>%
    dplyr::mutate(recall = as.numeric(recall),
                  caller = pretty_caller(sub("_detection_recall$", "", caller))) %>%
    dplyr::group_by(row, coverage, biological_class, caller) %>%
    dplyr::summarise(recall = mean(recall, na.rm = TRUE), .groups = "drop")
  ord <- df %>% dplyr::distinct(row, coverage, biological_class) %>%
    dplyr::arrange(coverage, biological_class)
  df$row <- factor(df$row, levels = rev(ord$row))
  n_callers <- dplyr::n_distinct(df$caller)
  ggplot(df, aes(recall, row)) +
    geom_line(aes(group = row), colour = "grey70", linewidth = 1) +
    geom_point(aes(colour = caller), size = 3) +
    scale_color_lab() + scale_x_continuous(limits = c(0, 1), labels = scales::percent) +
    labs(title = "Detection recall by caller",
         subtitle = sprintf(
           "Each row = coverage x class; grey connector spans the %d callers",
           n_callers),
         x = "Detection recall", y = NULL, colour = NULL)
}

# B4: F1 heatmap (harmonic mean of per-class recall and per-sample precision).
# Precision is the global-denominator per-sample value, averaged per coverage.
plot_f1 <- function(corr, prec) {
  df <- cond_metrics(corr, prec) %>%
    dplyr::mutate(col = paste0(coverage, "x\n", class_labs[as.character(biological_class)]))
  # Explicit column order: coverage ascending, then class in class_levels order.
  ord <- df %>% dplyr::distinct(col, coverage, biological_class) %>%
    dplyr::arrange(coverage, biological_class)
  df$col <- factor(df$col, levels = ord$col)
  ggplot(df, aes(col, caller, fill = f1)) +
    geom_tile(colour = "white", linewidth = 0.5) +
    geom_text(aes(label = sprintf("%.2f", f1)), size = 3) +
    scale_fill_gradient(low = "#FFF5EB", high = "#7F2704", limits = c(0, 1),
                        breaks = c(0, 0.5, 1), name = "F1",
                        guide = guide_colourbar(barwidth = grid::unit(3.5, "cm"),
                                                barheight = grid::unit(0.4, "cm"))) +
    labs(title = "F1 (detection x precision) by condition",
         subtitle = "Harmonic mean of recall and precision (precision = global-denominator, per sample)",
         x = NULL, y = NULL)
}
