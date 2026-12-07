"""Fixed texts of the mood experiment, written before any test item existed (2026-12-07)."""

EMOTIONS = ["sad", "angry", "anxious", "tired", "lonely", "happy"]

# The one sentence the second lookup asks with, per mood.
PROBES = {
    "sad": "主人难过、委屈、心情低落的时候",
    "angry": "主人生气、烦躁、被惹火的时候",
    "anxious": "主人焦虑、紧张、担心、心里没底的时候",
    "tired": "主人很累、压力大、快撑不住的时候",
    "lonely": "主人孤单、没人陪、想找人说话的时候",
    "happy": "主人开心、兴奋、有好事想分享的时候",
}

# Zero-shot anchors: what a person in that mood might say (half name the mood, half only the event).
ANCHORS = {
    "sad": ["我今天心里特别难受", "真的好委屈，想哭", "整个人都很低落，提不起劲", "有点失落，说不上来",
            "努力了那么久还是没选上我", "他连一句解释都没有就走了", "我做的东西被当众说得一无是处", "养了好多年的花还是没救活"],
    "angry": ["气死我了，真的忍不了", "今天烦得要命，谁都别惹我", "我现在火大得很", "越想越来气",
              "排了一小时的队结果被人插了", "说好的事他转头就不认账", "明明不是我的错却要我背锅", "楼上又在半夜装修"],
    "anxious": ["我好紧张，手心都是汗", "心里一直七上八下的", "越想越担心，睡不着", "总觉得要出事，心里没底",
                "明天就要出结果了", "检查报告还要等三天才出来", "下周一轮到我上台讲", "这个月的钱不知道够不够还"],
    "tired": ["我真的累得不想动了", "压力大到喘不过气", "感觉快撑不住了", "整个人像被掏空了一样",
              "连着加了两个星期的班", "回到家倒头就睡，饭都没吃", "事情一件接一件根本做不完", "今天从早站到晚没坐下过"],
    "lonely": ["一个人待着好孤单", "好想有个人陪我说说话", "感觉没人懂我", "屋里静得让人发慌",
               "周末又是一个人吃饭", "发出去的消息一直没人回", "朋友们都各自有事不来了", "过节就我一个人在这边"],
    "happy": ["我今天太开心了", "好兴奋，忍不住想跟你说", "特别有成就感", "心情好得不得了",
              "我的方案被选中了", "终于把驾照考下来了", "刚收到录取通知", "攒了半年的东西今天到手了"],
    "neutral": ["明天几点出门比较合适", "帮我记一下下周三要交材料", "这个东西一般怎么保存", "晚上吃面还是吃饭",
                "楼下新开了一家面馆", "最近天气有点热", "手机该换个壳了", "这条路周末不太好走",
                "我们组长今天被客户气坏了", "表妹考砸了在家哭", "邻居家孩子考上大学高兴坏了", "同事最近累得够呛"],
}

# A plain word list, the no-model baseline.
LEXICON = {
    "sad": ["难过", "难受", "委屈", "想哭", "低落", "失落", "伤心", "心酸", "心里堵", "不是滋味", "沮丧", "郁闷"],
    "angry": ["生气", "气死", "火大", "烦死", "好烦", "真烦", "烦躁", "来气", "恼火", "忍不了", "气人", "窝火"],
    "anxious": ["紧张", "焦虑", "担心", "不安", "没底", "害怕", "慌", "忐忑", "七上八下", "发愁", "睡不着"],
    "tired": ["好累", "累死", "太累", "累得", "撑不住", "压力", "疲惫", "掏空", "喘不过气", "熬不动", "扛不住", "心累"],
    "lonely": ["孤单", "孤独", "寂寞", "没人陪", "一个人", "没人说话", "没人懂", "冷清", "空荡荡"],
    "happy": ["开心", "高兴", "兴奋", "太棒", "激动", "成就感", "好消息", "乐坏", "美滋滋", "太好了", "幸福"],
}

# What the chat model would see for a `moods` argument of the memory tool (used to have a model tag memories).
MOODS_DESCRIPTION = (
    "moods (optional, a list of strings): the moods of the user in which this memory is especially worth recalling, "
    "because it says how the user behaves in that mood, what helps them then, or what to avoid. Zero to two of: "
    "sad, angry, anxious, tired, lonely, happy. Most memories have nothing to do with a mood: pass an empty list for them."
)
