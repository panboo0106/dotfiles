-- Personal Neovim plugin collection (panboo0106/my-plugins)
-- Single `config` owner via require("my_plugins").setup(opts):
-- Future sub-plugins can either be added under `opts` here or merged from
-- separate files (only contributing `keys` / `cmd` / `ft` / `opts`, never `config`).
--
-- immersive_translate unified HTTP environment variables (loaded from ~/.zshrc.private):
--   NVIM_TRANSLATE_API_KEY   (required for http engine)
--   NVIM_TRANSLATE_BASE_URL  (optional, default https://api.openai.com/v1)
--   NVIM_TRANSLATE_MODEL     (optional, default gpt-4o-mini)
--   NVIM_TRANSLATE_THINK     (optional, "false" | "true", default false)

return {
  {
    "panboo0106/my-plugins",
    url = "git@github.com:panboo0106/my-plugins.git",
    enabled = not vim.g.vscode,
    lazy = true,
    cmd = {
      "ImmersiveTranslateToggle",
      "ImmersiveTranslateOn",
      "ImmersiveTranslateOff",
      "ImmersiveTranslateRefresh",
      "ImmersiveTranslateEngine",
      "ImmersiveTranslateStatus",
    },
    keys = {
      { "<leader>ki", "<cmd>ImmersiveTranslateToggle<cr>", desc = "Immersive Translate: 开关" },
      { "<leader>kI", "<cmd>ImmersiveTranslateEngine<cr>", desc = "Immersive Translate: 切换引擎" },
    },
    opts = {
      immersive_translate = {
        enabled = true,
        -- "http" | "cli" | "google"
        engine = "http",
        target_lang = "zh-CN",
        think = false,
        fallback_to_google = true,
        context = {
          enabled = true,
          before = 3,
          after = 2,
        },
        http = {
          -- api_key  -> env NVIM_TRANSLATE_API_KEY
          -- base_url -> env NVIM_TRANSLATE_BASE_URL
          -- model    -> env NVIM_TRANSLATE_MODEL
          -- think    -> env NVIM_TRANSLATE_THINK (inherits top-level think=false)
        },
        cli = {
          provider = "auto", -- "auto" (claude -> codex) | "claude" | "codex"
          claude = {
            bin = "claude",
            model = "haiku",
            effort = "low",
          },
          codex = {
            bin = "codex",
            model = nil,
            reasoning_effort = "low",
            ignore_user_config = true,
          },
        },
      },
    },
    config = function(_, opts)
      require("my_plugins").setup(opts)
    end,
  },
  {
    "folke/which-key.nvim",
    optional = true,
    opts = {
      spec = {
        { "<leader>ki", icon = { icon = "󰗊", color = "cyan" } },
        { "<leader>kI", icon = { icon = "󰒓", color = "cyan" } },
      },
    },
  },
}
